"""Tests for balances, mining, rejection, restart, reorg, and two-node sync."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import galjoen.block as block
import galjoen.config as config
from galjoen.block import build_block, mine
from galjoen.chain import Chain, ChainError
from galjoen.config import INITIAL_REWARD, MAX_SUPPLY, block_reward
from galjoen.crypto import new_keypair
from galjoen.node import Node
from galjoen.tx import make_transfer


def setUpModule():
    # 8 leading zero bits is a few hundred hashes, so tests finish quickly.
    # A normal node still starts at the difficulty in config.py.
    block.INITIAL_BITS = 8


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.chain = Chain(self.tmp.name)
        self.private, self.public = new_keypair()

    def tearDown(self):
        self.tmp.cleanup()

    def _mine(self, miner: str | None = None) -> dict:
        template = self.chain.build_template(miner or self.public)
        found = mine(template)
        self.assertIsNotNone(found)
        self.assertEqual(self.chain.submit_block(found), "added")
        return found

    def test_genesis_pays_nobody(self):
        self.assertEqual(self.chain.height, 0)
        self.assertEqual(self.chain.state.supply, 0)
        self.assertEqual(self.chain.balance_of(self.chain.genesis_address), 0)
        self.assertEqual(sum(self.chain.state.balances.values()), 0)
        self.assertFalse(hasattr(self.chain, "_genesis_private"))
        self.assertFalse(hasattr(config, "GENESIS_SEED"))
        self.assertFalse(hasattr(config, "GENESIS_ALLOCATION"))
        meta = self.chain.blocks[0]["meta"]
        self.assertEqual(meta["token_symbol"], "GALJ")
        self.assertEqual(meta["country_code"], "ZA")
        self.assertEqual(meta["species"], "Dichistius capensis")
        self.assertEqual(meta["token_name"], "Galjoen")
        self.assertEqual(meta["network_id"], "galjoen-fair-1")
        self.assertEqual(meta["genesis_allocation"], 0)
        self.assertEqual(meta["max_supply"], MAX_SUPPLY)
        # 19,999,999.989 GALJ. See scheduled_mined_supply().
        self.assertEqual(MAX_SUPPLY, 1_999_999_998_900_000)
        self.assertEqual(config.format_coin(MAX_SUPPLY), "19999999.989")
        genesis = self.chain.blocks[0]["transactions"][0]
        self.assertEqual(genesis["type"], "genesis")
        self.assertEqual(genesis["amount"], 0)

    def test_mining_pays_the_reward_and_a_transfer_moves_it(self):
        self._mine()
        self.assertEqual(self.chain.balance_of(self.public), INITIAL_REWARD)
        other_private, other_public = new_keypair()
        self.chain.sign_transfer(self.private, self.public, other_public, 5 * 10**8, 10**8)
        self._mine()
        self.assertEqual(self.chain.balance_of(other_public), 5 * 10**8)
        # Spent 5 GALJ plus a 1 GALJ fee, and earned one more block reward.
        self.assertEqual(
            self.chain.balance_of(self.public),
            INITIAL_REWARD - 6 * 10**8 + block_reward(2) + 10**8,
        )

    def test_overspend_and_bad_signature_are_rejected(self):
        self._mine()
        with self.assertRaises(ChainError):
            self.chain.sign_transfer(
                self.private,
                self.public,
                self.chain.genesis_address,
                INITIAL_REWARD,
                1,
            )
        tx = make_transfer(
            self.private,
            self.public,
            self.chain.genesis_address,
            1,
            0,
            0,
        )
        tx["signature"] = "ab" * 64
        tx["id"] = "cd" * 32
        with self.assertRaises(ChainError):
            self.chain.add_transfer(tx)

    def test_restart_loads_the_same_chain(self):
        self._mine()
        height = self.chain.height
        chain_id = self.chain.chain_id
        again = Chain(self.tmp.name)
        self.assertEqual(again.height, height)
        self.assertEqual(again.chain_id, chain_id)
        self.assertEqual(again.balance_of(self.public), INITIAL_REWARD)

    def test_a_different_genesis_is_refused(self):
        lines = self.chain.path.read_text().splitlines()
        first = json.loads(lines[0])
        first["hash"] = "11" * 32
        self.chain.path.write_text(json.dumps(first) + "\n")
        with self.assertRaises(ChainError) as caught:
            Chain(self.tmp.name)
        self.assertIn("fair launch", str(caught.exception))

    def test_longer_fork_replaces_the_tip(self):
        first = self._mine()
        genesis = self.chain.blocks[0]
        other_private, other_public = new_keypair()
        competitor = build_block(
            genesis,
            other_public,
            [],
            block.INITIAL_BITS,
            0,
            self.chain.blocks[0]["meta"]["max_supply"],
        )
        self.assertIsNotNone(mine(competitor))
        self.assertEqual(self.chain.submit_block(competitor), "fork")
        self.assertEqual(self.chain.tip["hash"], first["hash"])
        extension = build_block(
            competitor,
            other_public,
            [],
            block.INITIAL_BITS,
            block_reward(1),
            self.chain.blocks[0]["meta"]["max_supply"],
        )
        self.assertIsNotNone(mine(extension))
        self.assertEqual(self.chain.submit_block(extension), "added")
        self.assertEqual(self.chain.tip["hash"], extension["hash"])
        self.assertEqual(self.chain.balance_of(self.public), 0)
        self.assertEqual(
            self.chain.balance_of(other_public),
            block_reward(1) + block_reward(2),
        )


class NodeTests(unittest.IsolatedAsyncioTestCase):
    async def test_peer_syncs_a_mined_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            miner = Node(
                data_dir=str(root / "miner"),
                host="127.0.0.1",
                p2p_port=0,
                api_port=0,
                mine=True,
            )
            await miner.start()
            try:
                peer = Node(
                    data_dir=str(root / "peer"),
                    host="127.0.0.1",
                    p2p_port=0,
                    api_port=0,
                    mine=False,
                    seeds=[f"127.0.0.1:{miner.p2p_port}"],
                )
                await peer.start()
                try:
                    for _ in range(80):
                        if peer.chain.height >= 1 and miner.chain.height >= 1:
                            break
                        await asyncio.sleep(0.1)
                    self.assertGreaterEqual(miner.chain.height, 1)
                    for _ in range(80):
                        if peer.chain.height == miner.chain.height:
                            break
                        await asyncio.sleep(0.1)
                    self.assertEqual(peer.chain.chain_id, miner.chain.chain_id)
                    self.assertEqual(peer.chain.height, miner.chain.height)
                    miner_address = miner.wallet["public"]
                    self.assertEqual(
                        peer.chain.balance_of(miner_address),
                        miner.chain.balance_of(miner_address),
                    )
                finally:
                    await peer.stop()
            finally:
                await miner.stop()

    async def test_faucet_is_gone_and_a_signed_transfer_confirms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            node = Node(
                data_dir=str(root / "node"),
                host="0.0.0.0",
                p2p_port=0,
                api_port=0,
                mine=False,
            )
            await node.start()
            try:
                self.assertEqual(node._http_sock.getsockname()[0], "127.0.0.1")
                self.assertEqual(node._servers[0].sockets[0].getsockname()[0], "0.0.0.0")

                def post(path, payload):
                    body = json.dumps(payload).encode()
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{node.api_port}{path}",
                        data=body,
                        headers={"Content-Type": "application/json"},
                    )
                    try:
                        with urllib.request.urlopen(request) as response:
                            return response.status, json.loads(response.read().decode())
                    except urllib.error.HTTPError as exc:
                        return exc.code, json.loads(exc.read().decode())

                status, faucet = await asyncio.to_thread(post, "/faucet", {"amount": "1"})
                self.assertEqual(status, 404)
                self.assertIn("faucet", faucet["error"])

                async with node.lock:
                    template = node.chain.build_template(node.wallet["public"])
                    found = mine(template)
                    self.assertEqual(node.chain.submit_block(found), "added")

                _other_private, other_public = new_keypair()
                status, sent = await asyncio.to_thread(
                    post,
                    "/tx",
                    {"to": other_public, "amount": "2.5", "fee": "0.1"},
                )
                self.assertEqual(status, 200)
                self.assertTrue(sent["accepted"])
                async with node.lock:
                    template = node.chain.build_template(node.wallet["public"])
                    found = mine(template)
                    self.assertEqual(node.chain.submit_block(found), "added")
                    balance = node.chain.balance_of(other_public)
                    found_tx = node.chain.find_tx(sent["id"])
                self.assertEqual(balance, int(2.5 * 10**8))
                self.assertTrue(found_tx["confirmed"])
                info = await asyncio.to_thread(
                    lambda: json.loads(
                        urllib.request.urlopen(
                            f"http://127.0.0.1:{node.api_port}/info",
                            timeout=2,
                        ).read().decode()
                    )
                )
                self.assertEqual(info["symbol"], "GALJ")
                self.assertEqual(info["token_name"], "Galjoen")
                self.assertEqual(info["country_code"], "ZA")
                self.assertEqual(info["network_id"], "galjoen-fair-1")
                self.assertEqual(info["genesis_allocation"], "0")
                self.assertEqual(info["max_supply"], "19999999.989")
            finally:
                await node.stop()

    async def test_api_answers_while_mining(self):
        # A high puzzle means the miner thread stays busy. The HTTP socket
        # is on its own thread and must still answer.
        old_bits = block.INITIAL_BITS
        block.INITIAL_BITS = 40
        try:
            with tempfile.TemporaryDirectory() as tmp:
                node = Node(
                    data_dir=tmp,
                    host="127.0.0.1",
                    p2p_port=0,
                    api_port=0,
                    mine=True,
                )
                await node.start()
                try:
                    def fetch():
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{node.api_port}/info",
                            timeout=2,
                        ) as response:
                            return json.loads(response.read().decode())

                    # Give the miner a moment to occupy its thread, then ask.
                    await asyncio.sleep(0.05)
                    started = asyncio.get_running_loop().time()
                    info = await asyncio.to_thread(fetch)
                    elapsed = asyncio.get_running_loop().time() - started
                    self.assertLess(elapsed, 2.0)
                    self.assertEqual(info["symbol"], "GALJ")
                    self.assertEqual(info["height"], 0)
                    self.assertEqual(node.chain.height, 0)
                finally:
                    await node.stop()
        finally:
            block.INITIAL_BITS = old_bits


if __name__ == "__main__":
    unittest.main()
