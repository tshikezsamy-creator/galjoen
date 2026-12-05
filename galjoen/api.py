"""Small HTTP API.

Read routes are open on the machine that runs the node: chain info,
balances, blocks, transactions. The listener binds to 127.0.0.1 unless
the operator sets --api-host. The peer port is separate and is the one
meant to be reachable from other machines.

POST /tx spends the wallet stored on this machine, so it answers only for
a connection from localhost, or for a caller that sends the matching
X-Api-Token header. A signed transfer can still be posted through
/tx/raw. There is no faucet: block 0 pays nobody, and nothing in this
process holds a genesis key.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading

from galjoen.chain import ChainError
from galjoen.config import format_coin, parse_coin, token_meta
from galjoen.crypto import is_address
from galjoen.tx import transfer_error


def _local(peer) -> bool:
    if not peer:
        return False
    host = peer[0]
    return host == "127.0.0.1" or host == "::1" or host.startswith("127.")


def _allowed(node, peer, headers) -> bool:
    token = getattr(node, "api_token", "") or ""
    supplied = headers.get("x-api-token", "")
    if token and supplied == token:
        return True
    return _local(peer)


def start_http_server(node) -> None:
    """Serve the API on a plain socket, off the mining loop.

    The mining loop stays free for peers and blocks. A request is read
    with a blocking socket so the reply is sent before the connection
    closes. Sharing that work with the mining loop dropped connections
    on macOS: curl reported "Empty reply from server" and the browser
    reported ERR_EMPTY_RESPONSE.
    """

    loop = asyncio.get_running_loop()
    # Localhost unless the operator set api_host. The peer port uses
    # node.host and can stay on 0.0.0.0. Do not fall back to that here.
    host = getattr(node, "api_host", None) or "127.0.0.1"
    if host in ("::", "::0"):
        host = "::"
        family = socket.AF_INET6
    else:
        family = socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((host, node.api_port))
        sock.listen(64)
        sock.settimeout(0.5)
    except OSError:
        sock.close()
        raise
    node.api_port = sock.getsockname()[1]
    node._http_sock = sock

    def accept_loop() -> None:
        while not node.stopped:
            try:
                conn, addr = sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=_handle_connection,
                args=(node, loop, conn, addr),
                name="galjoen-http",
                daemon=True,
            ).start()

    thread = threading.Thread(target=accept_loop, name="galjoen-http-accept", daemon=True)
    thread.start()
    node._http_thread = thread


def _handle_connection(node, loop, conn, addr) -> None:
    try:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(15)
        incoming = conn.makefile("rb")
        request = incoming.readline(65536)
        if not request:
            return
        headers: dict[str, str] = {}
        while True:
            line = incoming.readline(65536)
            if line in (b"\r\n", b"\n", b""):
                break
            if b":" not in line:
                continue
            key, value = line.decode("latin1").split(":", 1)
            headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or "0")
        if length > 1_000_000:
            _reply(conn, 400, {"error": "request body is too large"})
            return
        body = incoming.read(length) if length else b""
        parts = request.decode("latin1").split(" ")
        if len(parts) < 2:
            _reply(conn, 400, {"error": "bad request line"})
            return
        method, path = parts[0], parts[1].split("?", 1)[0]
        future = asyncio.run_coroutine_threadsafe(
            _route(node, method, path, body, headers, addr),
            loop,
        )
        status, payload = future.result(timeout=30)
        _reply(conn, status, payload)
    except Exception as exc:  # noqa: BLE001 - the socket should get a JSON error, not a traceback
        node.log(f"http error: {exc}")
        try:
            _reply(conn, 400, {"error": str(exc)})
        except Exception:
            pass
    finally:
        try:
            conn.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass


def _reply(conn, status: int, payload: dict) -> None:
    text = {
        200: "OK",
        400: "Bad Request",
        403: "Forbidden",
        404: "Not Found",
    }.get(status, "Error")
    raw = json.dumps(payload).encode()
    head = (
        f"HTTP/1.1 {status} {text}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(raw)}\r\n"
        "Connection: close\r\n"
        "\r\n"
    )
    conn.sendall(head.encode() + raw)


async def _route(node, method, path, body, headers, peer):
    if method == "GET" and path in ("/", "/info", "/health"):
        async with node.lock:
            return 200, node.info()
    if method == "GET" and path == "/wallet":
        return 200, {"address": node.wallet["public"]}
    if method == "GET" and path.startswith("/balance/"):
        address = path[len("/balance/") :]
        if not is_address(address):
            return 400, {"error": "address must be 64 hex characters"}
        async with node.lock:
            amount = node.chain.balance_of(address)
        return 200, {"address": address, "atomic": amount, "galj": format_coin(amount)}
    if method == "GET" and path.startswith("/block/"):
        try:
            height = int(path[len("/block/") :])
        except ValueError:
            return 400, {"error": "height must be an integer"}
        async with node.lock:
            block = node.chain.block_at(height)
        if block is None:
            return 404, {"error": "no block at that height"}
        return 200, block
    if method == "GET" and path.startswith("/tx/"):
        txid = path[len("/tx/") :]
        async with node.lock:
            found = node.chain.find_tx(txid)
        if found is None:
            return 404, {"error": "transaction not found"}
        return 200, found
    if method == "GET" and path == "/mempool":
        async with node.lock:
            txs = list(node.chain.mempool.values())
        return 200, {"count": len(txs), "transactions": txs}
    if method == "GET" and path == "/peers":
        return 200, {"peers": node.peer_snapshot()}
    if method == "POST" and path == "/faucet":
        return 404, {
            "error": "the faucet has been removed; every coin is created by mining"
        }
    if method == "POST" and path in ("/tx", "/tx/raw"):
        if path != "/tx/raw" and not _allowed(node, peer, headers):
            return 403, {
                "error": "this route spends a key on the node and is limited to localhost, "
                "or to a request with the right X-Api-Token header"
            }
        try:
            payload = json.loads(body.decode() or "{}")
        except json.JSONDecodeError:
            return 400, {"error": "body must be JSON"}
        try:
            async with node.lock:
                if path == "/tx/raw":
                    tx = payload.get("transaction", payload)
                    error = transfer_error(tx)
                    if error:
                        return 400, {"error": error}
                    node.chain.add_transfer(tx)
                else:
                    to = payload.get("to")
                    if not is_address(to or ""):
                        return 400, {"error": "to must be a 64 hex character address"}
                    amount = parse_coin(payload.get("amount", "0"))
                    fee = parse_coin(payload.get("fee", "0"))
                    tx = node.chain.sign_transfer(
                        node.wallet["private"],
                        node.wallet["public"],
                        to,
                        amount,
                        fee,
                    )
        except (ChainError, ValueError) as exc:
            return 400, {"error": str(exc)}
        await node.broadcast({"type": "tx", "tx": tx})
        return 200, {
            "id": tx["id"],
            "accepted": True,
            "transaction": tx,
            "note": "The transfer is in the mempool until a block includes it.",
        }
    if method == "GET":
        return 404, {"error": "not found", "meta": token_meta()}
    return 404, {"error": "not found"}
