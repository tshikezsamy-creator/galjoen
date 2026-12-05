"""Block headers, proof of work, and the genesis block.

The header is a single pipe-separated line. Mining only changes the nonce
at the end, so the node can hash that line millions of times a second
without rebuilding a JSON object. Every node hashes the same line, which
is what makes the proof-of-work check agree.
"""

from __future__ import annotations

import math
import time

from galjoen.config import (
    ADJUST_EVERY,
    BURN_ADDRESS,
    GENESIS_TIMESTAMP,
    INITIAL_BITS,
    MAX_BITS,
    MIN_BITS,
    TARGET_SECONDS,
    block_reward,
    token_meta,
)
from galjoen.crypto import canonical, sha256_hex
from galjoen.tx import make_coinbase, make_genesis_tx, tx_id

# One step of difficulty doubles (or halves) the expected work. The node
# moves at most two steps per adjustment so a burst of fast blocks cannot
# jump the puzzle from "easy" to "minutes per block" in one go.
MAX_BITS_STEP = 2


def header_prefix(block: dict) -> bytes:
    parts = [
        str(block["index"]),
        str(block["timestamp"]),
        block["previous_hash"],
        block["merkle_root"],
        str(block["difficulty"]),
        block["miner"],
    ]
    if block["index"] == 0:
        parts.append(canonical(block["meta"]).decode())
    return ("|".join(parts) + "|").encode()


def hash_header(block: dict) -> str:
    prefix = header_prefix(block)
    return sha256_hex(prefix + str(block["nonce"]).encode())


def hash_nonce(prefix: bytes, nonce: int) -> str:
    return sha256_hex(prefix + str(nonce).encode())


def meets_difficulty(hex_hash: str, bits: int) -> bool:
    """True when the first `bits` bits of the hash are zero."""

    if bits <= 0:
        return True
    if bits >= 256:
        return False
    return int(hex_hash, 16) < (1 << (256 - bits))


def merkle_root(transactions: list[dict]) -> str:
    layer = [tx["id"] for tx in transactions]
    if not layer:
        return sha256_hex(b"")
    while len(layer) > 1:
        if len(layer) % 2 == 1:
            layer.append(layer[-1])
        layer = [
            sha256_hex((left + right).encode())
            for left, right in zip(layer[0::2], layer[1::2])
        ]
    return layer[0]


def adjust_bits(old: int, actual_seconds: int, expected_seconds: int) -> int:
    """Move the puzzle so the recent blocks land nearer the target gap."""

    actual = max(1, int(actual_seconds))
    expected = max(1, int(expected_seconds))
    # log2(expected/actual), rounded, then clamped. Positive means the
    # chain was too fast and the next epoch should be harder.
    delta = round(math.log2(expected / actual))
    if delta > MAX_BITS_STEP:
        delta = MAX_BITS_STEP
    elif delta < -MAX_BITS_STEP:
        delta = -MAX_BITS_STEP
    return max(MIN_BITS, min(MAX_BITS, old + delta))


def expected_difficulty(blocks: list[dict], index: int) -> int:
    """Difficulty required at `index`, given the chain that precedes it."""

    if index <= 0:
        return 0
    if index == 1:
        return INITIAL_BITS
    if index < ADJUST_EVERY or index % ADJUST_EVERY != 0:
        return blocks[index - 1]["difficulty"]
    first = blocks[index - ADJUST_EVERY]
    last = blocks[index - 1]
    actual = max(1, last["timestamp"] - first["timestamp"])
    # The span runs from the first block of the window to the last, which
    # is (ADJUST_EVERY - 1) gaps between blocks.
    expected = TARGET_SECONDS * (ADJUST_EVERY - 1)
    return adjust_bits(last["difficulty"], actual, expected)


def coinbase_amount(height: int, fees: int, supply_before: int, max_supply: int) -> int:
    """Reward plus fees, shrunk if the reward would pass the supply cap."""

    room = max_supply - supply_before
    reward = min(block_reward(height), max(0, room))
    return reward + fees


def build_genesis() -> dict:
    """Block 0. It pays the burn address nothing, so the supply starts at zero.

    Every node builds this same block. Its hash is the chain id. A data
    directory from the premine demo has a different hash and will not load.
    """

    transactions = [make_genesis_tx(BURN_ADDRESS)]
    block = {
        "index": 0,
        "timestamp": GENESIS_TIMESTAMP,
        "transactions": transactions,
        "previous_hash": "0" * 64,
        "merkle_root": merkle_root(transactions),
        "difficulty": 0,
        "nonce": 0,
        "miner": BURN_ADDRESS,
        "meta": token_meta(),
    }
    block["hash"] = hash_header(block)
    return block


def build_block(
    parent: dict,
    miner: str,
    transactions: list[dict],
    difficulty: int,
    supply_before: int,
    max_supply: int,
    timestamp: int | None = None,
) -> dict:
    """Assemble an unmined block. The caller fills in a nonce that works."""

    fees = sum(tx["fee"] for tx in transactions)
    height = parent["index"] + 1
    coinbase = make_coinbase(
        miner,
        coinbase_amount(height, fees, supply_before, max_supply),
        height,
    )
    body = [coinbase, *transactions]
    # A new block has to be strictly later than its parent. On a fast
    # laptop several hashes can land inside one wall-clock second, so the
    # timestamp steps forward by one second when the clock has not.
    stamp = int(timestamp if timestamp is not None else time.time())
    stamp = max(stamp, int(parent["timestamp"]) + 1)
    return {
        "index": height,
        "timestamp": stamp,
        "transactions": body,
        "previous_hash": parent["hash"],
        "merkle_root": merkle_root(body),
        "difficulty": difficulty,
        "nonce": 0,
        "miner": miner,
    }


def mine_attempts(block: dict, attempts: int) -> dict | None:
    """Try `attempts` nonces starting at block['nonce']. Leave the nonce
    advanced when none of them work, so a caller can continue.

    Returns the block once a hash is good enough, or None.
    """

    prefix = header_prefix(block)
    bits = block["difficulty"]
    start = int(block.get("nonce") or 0)
    for nonce in range(start, start + attempts):
        digest = hash_nonce(prefix, nonce)
        if meets_difficulty(digest, bits):
            block["nonce"] = nonce
            block["hash"] = digest
            return block
    block["nonce"] = start + attempts
    return None


def mine(block: dict, should_stop=None, yield_every: int = 5000):
    """Find a nonce. `should_stop` is checked every `yield_every` hashes.

    Returns the block with hash and nonce set, or None if stopped.
    This function is synchronous. The node calls it in a worker thread
    only when it wants the event loop free; tests call it directly.
    """

    prefix = header_prefix(block)
    bits = block["difficulty"]
    nonce = int(block.get("nonce") or 0)
    checked = 0
    while True:
        if should_stop is not None and checked % yield_every == 0 and should_stop():
            return None
        digest = hash_nonce(prefix, nonce)
        if meets_difficulty(digest, bits):
            block["nonce"] = nonce
            block["hash"] = digest
            return block
        nonce += 1
        checked += 1
        if nonce > 2**63:
            return None
