"""The ledger.

Balances are not stored on their own. They are the result of replaying
every block from genesis, which means a node can throw the balances away
and rebuild them. The file on disk is the block list. Forks that are not
the longest valid chain stay in memory until the process stops.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from galjoen.block import (
    build_block,
    build_genesis,
    coinbase_amount,
    expected_difficulty,
    hash_header,
    meets_difficulty,
    merkle_root,
)
from galjoen.config import (
    BURN_ADDRESS,
    MAX_BLOCK_TXS,
    MAX_SUPPLY,
    format_coin,
)
from galjoen.tx import GENESIS_FROM, make_transfer, transfer_error, tx_id


class ChainError(Exception):
    pass


class State:
    def __init__(self) -> None:
        self.balances: dict[str, int] = {}
        self.nonces: dict[str, int] = {}
        self.supply = 0

    def copy(self) -> "State":
        other = State()
        other.balances = dict(self.balances)
        other.nonces = dict(self.nonces)
        other.supply = self.supply
        return other


class Chain:
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "chain.jsonl"
        # Block 0 names this address and pays it zero. There is no key.
        self.genesis_address = BURN_ADDRESS
        self.blocks: list[dict] = []
        self.by_hash: dict[str, dict] = {}
        self.state = State()
        self.mempool: dict[str, dict] = {}
        self._load_or_create()

    @property
    def height(self) -> int:
        return self.blocks[-1]["index"]

    @property
    def tip(self) -> dict:
        return self.blocks[-1]

    @property
    def tip_hash(self) -> str:
        return self.tip["hash"]

    @property
    def chain_id(self) -> str:
        return self.blocks[0]["hash"]

    def balance_of(self, address: str) -> int:
        return self.state.balances.get(address, 0)

    def available(self, address: str) -> int:
        """Balance minus transfers from this address that are still in the mempool."""

        left = self.balance_of(address)
        for tx in self.mempool.values():
            if tx["from"] == address:
                left -= tx["amount"] + tx["fee"]
        return left

    def next_nonce(self, address: str) -> int:
        nonce = self.state.nonces.get(address, 0)
        pending = [tx["nonce"] for tx in self.mempool.values() if tx["from"] == address]
        if not pending:
            return nonce
        return max(pending) + 1

    def add_transfer(self, tx: dict) -> str:
        """Check a signed transfer and keep it until a block includes it."""

        error = transfer_error(tx)
        if error:
            raise ChainError(error)
        if tx["id"] in self.mempool or self._tx_already_mined(tx["id"]):
            raise ChainError("transaction is already known")
        if tx["nonce"] != self.next_nonce(tx["from"]):
            raise ChainError(
                f"nonce must be {self.next_nonce(tx['from'])}, got {tx['nonce']}"
            )
        cost = tx["amount"] + tx["fee"]
        if cost > self.available(tx["from"]):
            raise ChainError(
                f"balance too low: have {format_coin(self.available(tx['from']))} GALJ"
            )
        self.mempool[tx["id"]] = tx
        return tx["id"]

    def sign_transfer(self, private_hex: str, public_hex: str, to_address: str, amount: int, fee: int) -> dict:
        tx = make_transfer(
            private_hex,
            public_hex,
            to_address,
            amount,
            fee,
            self.next_nonce(public_hex),
        )
        self.add_transfer(tx)
        return tx

    def build_template(self, miner: str) -> dict:
        chosen: list[dict] = []
        preview = self.state.copy()
        pending_nonce: dict[str, int] = {}
        for tx in list(self.mempool.values()):
            if len(chosen) >= MAX_BLOCK_TXS:
                break
            sender = tx["from"]
            expect = pending_nonce.get(sender, preview.nonces.get(sender, 0))
            if tx["nonce"] != expect:
                continue
            cost = tx["amount"] + tx["fee"]
            if preview.balances.get(sender, 0) < cost:
                continue
            preview.balances[sender] -= cost
            preview.balances[tx["to"]] = preview.balances.get(tx["to"], 0) + tx["amount"]
            pending_nonce[sender] = expect + 1
            chosen.append(tx)
        difficulty = expected_difficulty(self.blocks, self.height + 1)
        return build_block(
            self.tip,
            miner,
            chosen,
            difficulty,
            self.state.supply,
            MAX_SUPPLY,
        )

    def submit_block(self, block: dict) -> str:
        """Accept a block if it extends the longest valid chain we know.

        Returns "added", "exists", "fork", or raises ChainError.
        A block that links to an older block is kept. If the branch it
        sits on becomes strictly longer than the current tip, the node
        switches to that branch and replays balances from genesis.
        """

        digest = block.get("hash")
        if isinstance(digest, str) and digest in self.by_hash:
            return "exists"
        self._check_static(block)
        if block["index"] == 0:
            raise ChainError("genesis is created locally and is not accepted from peers")
        parent = self.by_hash.get(block["previous_hash"])
        if parent is None:
            raise ChainError("parent block is not known")
        if block["index"] != parent["index"] + 1:
            raise ChainError("index does not follow the parent")
        if block["timestamp"] <= parent["timestamp"]:
            raise ChainError("timestamp does not move forward")
        if block["timestamp"] > int(time.time()) + 120:
            raise ChainError("timestamp is too far in the future")
        branch = self._branch_ending_at(parent)
        difficulty = expected_difficulty(branch, block["index"])
        if block["difficulty"] != difficulty:
            raise ChainError(
                f"difficulty must be {difficulty}, block says {block['difficulty']}"
            )
        if not meets_difficulty(digest, difficulty):
            raise ChainError("proof of work is too weak")
        state = self._replay(branch)
        self._check_body(block, state)
        self.by_hash[digest] = block
        branch_with_block = branch + [block]
        if len(branch_with_block) > len(self.blocks):
            self._switch(branch_with_block)
            return "added"
        return "fork"

    def _switch(self, blocks: list[dict]) -> None:
        self.blocks = blocks
        self.state = self._replay(blocks)
        self._rewrite()
        self._purge_mempool()

    def _purge_mempool(self) -> None:
        by_sender: dict[str, list[dict]] = {}
        for tx in self.mempool.values():
            if self._tx_already_mined(tx["id"]) or transfer_error(tx):
                continue
            by_sender.setdefault(tx["from"], []).append(tx)
        final: dict[str, dict] = {}
        for sender, txs in by_sender.items():
            expect = self.state.nonces.get(sender, 0)
            balance = self.balance_of(sender)
            for tx in sorted(txs, key=lambda item: item["nonce"]):
                if tx["nonce"] != expect:
                    continue
                cost = tx["amount"] + tx["fee"]
                if balance < cost:
                    continue
                balance -= cost
                final[tx["id"]] = tx
                expect += 1
        self.mempool = final

    def _tx_already_mined(self, txid: str) -> bool:
        for block in self.blocks:
            for tx in block["transactions"]:
                if tx["id"] == txid:
                    return True
        return False

    def _branch_ending_at(self, block: dict) -> list[dict]:
        chain = []
        current = block
        while True:
            chain.append(current)
            if current["index"] == 0:
                break
            current = self.by_hash[current["previous_hash"]]
        chain.reverse()
        return chain

    def _load_or_create(self) -> None:
        if not self.path.exists():
            genesis = build_genesis()
            self.blocks = [genesis]
            self.by_hash = {genesis["hash"]: genesis}
            self.state = self._replay(self.blocks)
            self._rewrite()
            return
        loaded = []
        with self.path.open() as handle:
            for line_number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    loaded.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise ChainError(f"{self.path}:{line_number} is not valid JSON") from exc
        if not loaded:
            raise ChainError(f"{self.path} is empty")
        self._install_verified(loaded)

    def _install_verified(self, blocks: list[dict]) -> None:
        expected = build_genesis()
        if blocks[0].get("hash") != expected["hash"]:
            raise ChainError(
                "genesis block does not match this software "
                "(the chain id changed for the fair launch). "
                "Delete the data directory and start again"
            )
        by_hash: dict[str, dict] = {}
        # Validate in order against a temporary index so a bad difficulty
        # or a broken link is rejected before those blocks become the tip.
        self.by_hash = {}
        for block in blocks:
            self._check_static(block)
            if block["index"] == 0:
                if block["previous_hash"] != "0" * 64:
                    raise ChainError("genesis parent is wrong")
            else:
                parent = by_hash.get(block["previous_hash"])
                if parent is None:
                    raise ChainError(f"block {block['index']} is missing its parent on disk")
                if block["index"] != parent["index"] + 1:
                    raise ChainError("stored blocks are not in order")
                if block["timestamp"] <= parent["timestamp"]:
                    raise ChainError("stored block timestamp moves backwards")
                self.by_hash = by_hash
                branch = self._branch_ending_at(parent)
                difficulty = expected_difficulty(branch, block["index"])
                if block["difficulty"] != difficulty or not meets_difficulty(block["hash"], difficulty):
                    raise ChainError(f"block {block['index']} has bad proof of work")
            by_hash[block["hash"]] = block
        self.by_hash = by_hash
        self.blocks = blocks
        self.state = self._replay(blocks)

    def _rewrite(self) -> None:
        temporary = self.path.with_suffix(".jsonl.tmp")
        with temporary.open("w") as handle:
            for block in self.blocks:
                handle.write(json.dumps(block, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)

    def _replay(self, blocks: list[dict]) -> State:
        state = State()
        for block in blocks:
            self._check_body(block, state)
            self._apply(block, state)
        return state

    def _check_static(self, block: dict) -> None:
        """Checks that do not depend on which chain the block extends."""

        required = (
            "index",
            "timestamp",
            "transactions",
            "previous_hash",
            "merkle_root",
            "difficulty",
            "nonce",
            "miner",
            "hash",
        )
        for field in required:
            if field not in block:
                raise ChainError(f"block is missing {field}")
        if not isinstance(block["index"], int) or isinstance(block["index"], bool):
            raise ChainError("index must be an integer")
        if not isinstance(block["timestamp"], int) or isinstance(block["timestamp"], bool):
            raise ChainError("timestamp must be an integer")
        if not isinstance(block["difficulty"], int) or isinstance(block["difficulty"], bool):
            raise ChainError("difficulty must be an integer")
        if not isinstance(block["nonce"], int) or isinstance(block["nonce"], bool):
            raise ChainError("nonce must be an integer")
        if not isinstance(block["transactions"], list) or not block["transactions"]:
            raise ChainError("block has no transactions")
        if merkle_root(block["transactions"]) != block["merkle_root"]:
            raise ChainError("merkle root does not match the transactions")
        from galjoen.crypto import is_address

        if not is_address(block["miner"]):
            raise ChainError("miner address is not valid")
        digest = hash_header(block)
        if digest != block["hash"]:
            raise ChainError("hash does not match the header")
        if block["index"] == 0 and block["timestamp"] != build_genesis()["timestamp"]:
            raise ChainError("genesis timestamp mismatch")

    def _check_body(self, block: dict, state: State) -> None:
        txs = block["transactions"]
        if block["index"] == 0:
            if len(txs) != 1 or txs[0]["type"] != "genesis":
                raise ChainError("genesis block must contain only the genesis transaction")
            if txs[0]["to"] != BURN_ADDRESS or txs[0]["from"] != GENESIS_FROM:
                raise ChainError("genesis transaction does not match the burn address")
            if txs[0]["amount"] != 0:
                raise ChainError("genesis block must pay nothing")
            if txs[0]["id"] != tx_id(txs[0]):
                raise ChainError("genesis transaction id mismatch")
            return
        if txs[0].get("type") != "coinbase":
            raise ChainError("the first transaction must be the coinbase")
        if any(tx.get("type") == "coinbase" for tx in txs[1:]):
            raise ChainError("a block can have only one coinbase")
        fees = 0
        preview = state.copy()
        for tx in txs[1:]:
            error = transfer_error(tx)
            if error:
                raise ChainError(error)
            if tx["nonce"] != preview.nonces.get(tx["from"], 0):
                raise ChainError("transfer nonce is not the next one")
            cost = tx["amount"] + tx["fee"]
            if preview.balances.get(tx["from"], 0) < cost:
                raise ChainError("transfer spends more than the balance")
            preview.balances[tx["from"]] -= cost
            preview.balances[tx["to"]] = preview.balances.get(tx["to"], 0) + tx["amount"]
            preview.nonces[tx["from"]] = tx["nonce"] + 1
            fees += tx["fee"]
        expected = coinbase_amount(block["index"], fees, state.supply, MAX_SUPPLY)
        coinbase = txs[0]
        if coinbase["to"] != block["miner"] or coinbase["amount"] != expected:
            raise ChainError("coinbase does not match the reward and fees")
        if coinbase["id"] != tx_id(coinbase):
            raise ChainError("coinbase id mismatch")

    def _apply(self, block: dict, state: State) -> None:
        for tx in block["transactions"]:
            kind = tx["type"]
            if kind == "genesis":
                # Amount is required to be zero. Nothing is credited.
                if tx["amount"] != 0:
                    raise ChainError("genesis block must pay nothing")
            elif kind == "coinbase":
                state.balances[tx["to"]] = state.balances.get(tx["to"], 0) + tx["amount"]
                # Fees were already deducted from the senders. Only the
                # scheduled reward (coinbase minus fees) is new supply.
                fees = sum(item["fee"] for item in block["transactions"][1:])
                state.supply += tx["amount"] - fees
            elif kind == "transfer":
                cost = tx["amount"] + tx["fee"]
                state.balances[tx["from"]] -= cost
                state.balances[tx["to"]] = state.balances.get(tx["to"], 0) + tx["amount"]
                state.nonces[tx["from"]] = tx["nonce"] + 1
            else:
                raise ChainError(f"unknown transaction type {kind}")

    def block_at(self, height: int) -> dict | None:
        if height < 0 or height >= len(self.blocks):
            return None
        if self.blocks[height]["index"] != height:
            return None
        return self.blocks[height]

    def find_tx(self, txid: str) -> dict | None:
        if txid in self.mempool:
            return {"transaction": self.mempool[txid], "height": None, "confirmed": False}
        for block in self.blocks:
            for tx in block["transactions"]:
                if tx["id"] == txid:
                    return {"transaction": tx, "height": block["index"], "confirmed": True}
        return None
