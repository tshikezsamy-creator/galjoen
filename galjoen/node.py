"""A running Galjoen node: one chain, one wallet, mining, peers, and HTTP."""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from pathlib import Path

from galjoen.api import start_http_server
from galjoen.block import expected_difficulty, mine_attempts
from galjoen.chain import Chain, ChainError
from galjoen.config import API_PORT, NETWORK_ID, P2P_PORT, format_coin
from galjoen.crypto import new_keypair
from galjoen.p2p import dial, parse_host_port, send, serve_peer

# Hashes tried between checks for a new tip or a new transfer. At a couple
# of million hashes a second this is a short pause, not a stalled node.
MINE_BATCH = 200_000


class Node:
    def __init__(
        self,
        data_dir: str,
        host: str = "0.0.0.0",
        p2p_port: int = P2P_PORT,
        api_port: int = API_PORT,
        public_addr: str = "",
        seeds: list[str] | None = None,
        mine: bool = True,
        api_token: str = "",
        api_host: str = "127.0.0.1",
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.host = host
        self.api_host = api_host or "127.0.0.1"
        self.p2p_port = p2p_port
        self.api_port = api_port
        self.public_addr = public_addr.strip()
        self.seeds = [item.strip() for item in (seeds or []) if item.strip()]
        self.do_mine = mine
        self.api_token = api_token
        self.chain = Chain(self.data_dir)
        self.wallet = self._load_wallet()
        self.node_id = self._load_node_id()
        self.lock = asyncio.Lock()
        self.peer_lock = asyncio.Lock()
        self.peers: dict = {}
        self.known_peers: set[str] = set(self.seeds)
        self._load_known_peers()
        self.dialing: set[str] = set()
        self.stopped = False
        self._servers = []
        self._tasks = []

    def log(self, message: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)

    def hello_message(self) -> dict:
        from galjoen.config import PROTOCOL_VERSION

        return {
            "type": "hello",
            "version": PROTOCOL_VERSION,
            "network_id": NETWORK_ID,
            "chain_id": self.chain.chain_id,
            "height": self.chain.height,
            "node_id": self.node_id,
            "listen": self.public_addr,
        }

    def info(self) -> dict:
        meta = self.chain.blocks[0].get("meta") or {}
        return {
            "token_name": meta.get("token_name"),
            "symbol": meta.get("token_symbol"),
            "country_code": meta.get("country_code"),
            "species": meta.get("species"),
            "decimals": meta.get("decimals"),
            "network_id": meta.get("network_id"),
            "height": self.chain.height,
            "difficulty": expected_difficulty(self.chain.blocks, self.chain.height + 1),
            "chain_id": self.chain.chain_id,
            "supply": format_coin(self.chain.state.supply),
            "supply_atomic": self.chain.state.supply,
            "max_supply": format_coin(meta.get("max_supply", 0)),
            "genesis_allocation": format_coin(meta.get("genesis_allocation", 0)),
            "genesis_address": self.chain.genesis_address,
            "mempool": len(self.chain.mempool),
            "peers": len(self.peers),
            "wallet": self.wallet["public"],
        }

    def peer_snapshot(self) -> list[dict]:
        rows = []
        for conn in self.peers.values():
            rows.append(
                {
                    "node_id": conn.node_id,
                    "listen": conn.listen,
                    "remote": str(conn.remote),
                    "height": conn.height,
                }
            )
        return rows

    def known_peer_list(self) -> list[str]:
        items = set(self.known_peers)
        if self.public_addr:
            items.add(self.public_addr)
        return sorted(items)[:32]

    def remember_peer(self, address: str) -> None:
        if not parse_host_port(address):
            return
        if address == self.public_addr:
            return
        if address not in self.known_peers:
            self.known_peers.add(address)
            self._save_known_peers()

    async def broadcast(self, payload: dict, skip_id: str | None = None) -> None:
        async with self.peer_lock:
            targets = [conn for conn in self.peers.values() if conn.node_id != skip_id]
        dead = []
        for conn in targets:
            try:
                await send(conn, payload)
            except (ConnectionError, OSError):
                dead.append(conn.node_id)
        if dead:
            async with self.peer_lock:
                for node_id in dead:
                    self.peers.pop(node_id, None)

    async def start(self) -> None:
        p2p = await asyncio.start_server(
            lambda reader, writer: serve_peer(self, reader, writer),
            self.host,
            self.p2p_port,
        )
        self._servers = [p2p]
        self.p2p_port = p2p.sockets[0].getsockname()[1]
        start_http_server(self)
        if not self.public_addr and self.host not in ("0.0.0.0", "::", ""):
            self.public_addr = f"{self.host}:{self.p2p_port}"
        self._tasks = [
            asyncio.create_task(self._maintain(), name="maintain"),
        ]
        if self.do_mine:
            self._tasks.append(asyncio.create_task(self._mine_loop(), name="mine"))
        self._announce()

    def _announce(self) -> None:
        balance = format_coin(self.chain.balance_of(self.wallet["public"]))
        self.log("Galjoen node")
        self.log(f"  token:    Galjoen (GALJ), country code ZA")
        self.log(f"  chain:    {self.chain.chain_id}")
        self.log(f"  height:   {self.chain.height}")
        self.log(f"  wallet:   {self.wallet['public']} ({balance} GALJ)")
        self.log("  genesis:  block 0 pays nobody")
        self.log(f"  p2p:      {self.host}:{self.p2p_port}")
        self.log(f"  api:      http://{self.api_host}:{self.api_port}/info")
        if self.public_addr:
            self.log(f"  advertise {self.public_addr}")
        else:
            self.log("  no --public-addr set; other machines cannot dial this node back")
        if self.do_mine:
            self.log("  mining:   on")
        else:
            self.log("  mining:   off")

    async def serve_forever(self) -> None:
        await self.start()
        try:
            await asyncio.Future()
        finally:
            await self.stop()

    async def stop(self) -> None:
        self.stopped = True
        http_sock = getattr(self, "_http_sock", None)
        if http_sock is not None:
            try:
                http_sock.close()
            except OSError:
                pass
        http_thread = getattr(self, "_http_thread", None)
        if http_thread is not None:
            http_thread.join(timeout=2)
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        for server in self._servers:
            server.close()
            await server.wait_closed()
        async with self.peer_lock:
            conns = list(self.peers.values())
            self.peers.clear()
        for conn in conns:
            conn.writer.close()

    async def _mine_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while not self.stopped:
            async with self.lock:
                template = self.chain.build_template(self.wallet["public"])
                tip = self.chain.tip_hash
            found = await loop.run_in_executor(None, mine_attempts, template, MINE_BATCH)
            if self.stopped:
                return
            if found is None:
                await asyncio.sleep(0)
                continue
            async with self.lock:
                if self.chain.tip_hash != tip:
                    continue
                try:
                    result = self.chain.submit_block(found)
                except ChainError as exc:
                    self.log(f"mined block rejected: {exc}")
                    continue
            if result == "added":
                reward = found["transactions"][0]["amount"]
                self.log(
                    f"mined block {found['index']} "
                    f"{found['hash'][:16]}… pays {format_coin(reward)} GALJ"
                )
                await self.broadcast({"type": "block", "block": found})

    async def _maintain(self) -> None:
        while not self.stopped:
            await self._dial_known()
            await self._ping()
            await asyncio.sleep(15)

    async def _dial_known(self) -> None:
        targets = list(self.known_peers)
        for address in targets:
            parsed = parse_host_port(address)
            if not parsed:
                continue
            if self._already_connected(address):
                continue
            if address in self.dialing or len(self.peers) >= 12:
                continue
            self.dialing.add(address)
            asyncio.create_task(self._dial_one(address, parsed[0], parsed[1]))

    async def _dial_one(self, address: str, host: str, port: int) -> None:
        try:
            await dial(self, host, port)
        finally:
            self.dialing.discard(address)

    def _already_connected(self, address: str) -> bool:
        for conn in self.peers.values():
            if conn.listen == address:
                return True
            if conn.remote and f"{conn.remote[0]}:{conn.remote[1]}" == address:
                return True
        return False

    async def _ping(self) -> None:
        now = time.time()
        stale = []
        async with self.peer_lock:
            conns = list(self.peers.values())
        for conn in conns:
            if now - conn.last_seen > 90:
                stale.append(conn.node_id)
                continue
            try:
                await send(conn, {"type": "ping", "n": int(now)})
            except (ConnectionError, OSError):
                stale.append(conn.node_id)
        if stale:
            async with self.peer_lock:
                for node_id in stale:
                    conn = self.peers.pop(node_id, None)
                    if conn:
                        conn.writer.close()

    def _load_wallet(self) -> dict:
        path = self.data_dir / "wallet.json"
        if path.exists():
            data = json.loads(path.read_text())
            if "private" in data and "public" in data:
                return data
        private, public = new_keypair()
        data = {"private": private, "public": public}
        path.write_text(json.dumps(data))
        os.chmod(path, 0o600)
        return data

    def _load_node_id(self) -> str:
        path = self.data_dir / "node_id"
        if path.exists():
            existing = path.read_text().strip()
            if existing:
                return existing
        node_id = uuid.uuid4().hex
        path.write_text(node_id)
        return node_id

    def _load_known_peers(self) -> None:
        path = self.data_dir / "peers.json"
        if not path.exists():
            return
        try:
            loaded = json.loads(path.read_text())
        except json.JSONDecodeError:
            return
        if isinstance(loaded, list):
            for item in loaded:
                if parse_host_port(item):
                    self.known_peers.add(item)

    def _save_known_peers(self) -> None:
        path = self.data_dir / "peers.json"
        path.write_text(json.dumps(sorted(self.known_peers)))
