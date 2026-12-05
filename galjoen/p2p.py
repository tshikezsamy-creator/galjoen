"""Peer-to-peer transport.

Each connection speaks newline-delimited JSON. The first message either
side sends is hello: the chain id, the height, and the address this node
can be dialed on. After that, nodes swap peer lists, blocks, and transfers.

A node only keeps blocks whose genesis hash matches its own. That hash is
the chain id. A peer on a different chain (the premine demo, or any other
genesis) is disconnected. Hello also requires the same protocol version.
"""

from __future__ import annotations

import asyncio
import json
import time

from galjoen.chain import ChainError
from galjoen.config import MAX_MESSAGE_BYTES, MAX_PEERS, NETWORK_ID, PROTOCOL_VERSION


class Conn:
    def __init__(self, reader, writer, remote) -> None:
        self.reader = reader
        self.writer = writer
        self.remote = remote
        self.lock = asyncio.Lock()
        self.node_id = ""
        self.listen = ""
        self.height = 0
        self.asked_full = False
        self.last_seen = time.time()


def parse_host_port(value: str):
    """Accept IPv4 or a domain, written as host:port. IPv6 needs a domain name."""

    if not isinstance(value, str) or value.count(":") != 1:
        return None
    host, port_text = value.split(":")
    if not host or host == "0.0.0.0" or len(host) > 253:
        return None
    if not port_text.isdigit():
        return None
    port = int(port_text)
    if not 1 <= port <= 65535:
        return None
    return host, port


async def send(conn: Conn, payload: dict) -> None:
    data = json.dumps(payload, separators=(",", ":")).encode() + b"\n"
    async with conn.lock:
        conn.writer.write(data)
        await conn.writer.drain()


async def serve_peer(node, reader, writer) -> None:
    remote = writer.get_extra_info("peername")
    conn = Conn(reader, writer, remote)
    try:
        await send(conn, node.hello_message())
        raw = await asyncio.wait_for(reader.readline(), timeout=10)
        if not raw or len(raw) > MAX_MESSAGE_BYTES:
            return
        try:
            hello = json.loads(raw.decode())
        except json.JSONDecodeError:
            return
        if not _accept_hello(node, conn, hello):
            return
        async with node.peer_lock:
            if len(node.peers) >= MAX_PEERS:
                return
            node.peers[conn.node_id] = conn
        if conn.listen:
            node.remember_peer(conn.listen)
        await send(conn, {"type": "peers", "peers": node.known_peer_list()})
        if conn.height > node.chain.height:
            await send(conn, {"type": "getblocks", "have_height": node.chain.height})
        while not node.stopped:
            raw = await reader.readline()
            if not raw:
                break
            if len(raw) > MAX_MESSAGE_BYTES:
                break
            conn.last_seen = time.time()
            try:
                message = json.loads(raw.decode())
            except json.JSONDecodeError:
                break
            await handle_message(node, conn, message)
    except (asyncio.TimeoutError, ConnectionError, OSError):
        pass
    finally:
        async with node.peer_lock:
            current = node.peers.get(conn.node_id)
            if current is conn:
                node.peers.pop(conn.node_id, None)
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


def _accept_hello(node, conn: Conn, hello: dict) -> bool:
    if not isinstance(hello, dict) or hello.get("type") != "hello":
        return False
    if hello.get("version") != PROTOCOL_VERSION:
        return False
    if hello.get("network_id") != NETWORK_ID:
        node.log("closing a peer: it is on a different network")
        return False
    if hello.get("chain_id") != node.chain.chain_id:
        node.log("closing a peer: it is on a different chain")
        return False
    node_id = hello.get("node_id")
    if not isinstance(node_id, str) or not node_id or node_id == node.node_id:
        return False
    if node_id in node.peers:
        return False
    conn.node_id = node_id
    conn.height = int(hello.get("height") or 0)
    listen = hello.get("listen") or ""
    if listen and parse_host_port(listen):
        conn.listen = listen
    return True


async def handle_message(node, conn: Conn, message: dict) -> None:
    kind = message.get("type")
    if kind == "ping":
        await send(conn, {"type": "pong", "n": message.get("n")})
        return
    if kind == "pong":
        return
    if kind == "peers":
        for item in message.get("peers") or []:
            if parse_host_port(item):
                node.remember_peer(item)
        return
    if kind == "getblocks":
        have = int(message.get("have_height") or 0)
        async with node.lock:
            if have < 0:
                chunk = node.chain.blocks[:32]
            else:
                chunk = [block for block in node.chain.blocks if block["index"] > have][:32]
        if chunk:
            await send(conn, {"type": "blocks", "blocks": chunk})
        return
    if kind == "blocks":
        blocks = message.get("blocks") or []
        if not isinstance(blocks, list):
            return
        advanced = False
        for block in blocks[:32]:
            if not isinstance(block, dict):
                continue
            # Every node builds the same genesis. Skip it instead of
            # submitting it again when a peer sends their whole chain.
            if block.get("index") == 0:
                if block.get("hash") != node.chain.chain_id:
                    node.log("closing a block batch: genesis does not match")
                    return
                continue
            async with node.lock:
                try:
                    result = node.chain.submit_block(block)
                except ChainError as exc:
                    node.log(f"rejected a block: {exc}")
                    return
            if result == "added":
                advanced = True
                await node.broadcast({"type": "block", "block": block}, skip_id=conn.node_id)
        # Ask for the next batch only when this one moved our tip. A batch
        # of blocks we already have must not turn into a request loop.
        if advanced and (len(blocks) == 32 or conn.height > node.chain.height):
            await send(conn, {"type": "getblocks", "have_height": node.chain.height})
        return
    if kind == "block":
        block = message.get("block")
        if not isinstance(block, dict):
            return
        ask = None
        async with node.lock:
            try:
                result = node.chain.submit_block(block)
            except ChainError as exc:
                # A block can arrive before the parent that links it. Ask
                # once for the missing history instead of dropping the peer.
                if "parent block is not known" in str(exc) and not conn.asked_full:
                    conn.asked_full = True
                    ask = node.chain.height
                else:
                    node.log(f"rejected a block: {exc}")
                result = "bad"
        if ask is not None:
            await send(conn, {"type": "getblocks", "have_height": ask})
            return
        if result == "added":
            conn.height = max(conn.height, block["index"])
            await node.broadcast({"type": "block", "block": block}, skip_id=conn.node_id)
        elif result == "fork" and not conn.asked_full:
            # Their block links to an older parent. Pull history once in
            # case the branch they are on is actually longer than ours.
            conn.asked_full = True
            await send(conn, {"type": "getblocks", "have_height": -1})
        return
    if kind == "tx":
        tx = message.get("tx")
        if not isinstance(tx, dict):
            return
        async with node.lock:
            try:
                node.chain.add_transfer(tx)
            except ChainError:
                return
        await node.broadcast({"type": "tx", "tx": tx}, skip_id=conn.node_id)


async def dial(node, host: str, port: int) -> None:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=5,
        )
    except (asyncio.TimeoutError, OSError):
        return
    await serve_peer(node, reader, writer)
