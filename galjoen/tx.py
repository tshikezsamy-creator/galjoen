"""Transfers and the two special transactions that create coins.

A normal transfer moves GALJ from one address to another and pays a fee
to the miner. A coinbase transaction pays the miner the block reward plus
those fees. The genesis transaction in block 0 pays nothing: there is no
premine and no genesis key. Coinbase and genesis are not signed: the
block rules fix their amounts, so a signature would not add a check.
"""

from __future__ import annotations

from galjoen.crypto import canonical, is_address, sha256_hex, verify

GENESIS_FROM = "genesis"
COINBASE_FROM = "coinbase"


def tx_core(tx: dict) -> dict:
    return {
        "type": tx["type"],
        "from": tx["from"],
        "to": tx["to"],
        "amount": tx["amount"],
        "fee": tx["fee"],
        "nonce": tx["nonce"],
    }


def signing_bytes(tx: dict) -> bytes:
    return canonical(tx_core(tx))


def tx_id(tx: dict) -> str:
    body = tx_core(tx)
    body["signature"] = tx.get("signature") or ""
    return sha256_hex(canonical(body))


def make_genesis_tx(to_address: str) -> dict:
    tx = {
        "type": "genesis",
        "from": GENESIS_FROM,
        "to": to_address,
        "amount": 0,
        "fee": 0,
        "nonce": 0,
        "signature": "",
    }
    tx["id"] = tx_id(tx)
    return tx


def make_coinbase(to_address: str, amount: int, height: int) -> dict:
    tx = {
        "type": "coinbase",
        "from": COINBASE_FROM,
        "to": to_address,
        "amount": amount,
        "fee": 0,
        "nonce": height,
        "signature": "",
    }
    tx["id"] = tx_id(tx)
    return tx


def make_transfer(
    private_hex: str,
    public_hex: str,
    to_address: str,
    amount: int,
    fee: int,
    nonce: int,
) -> dict:
    tx = {
        "type": "transfer",
        "from": public_hex,
        "to": to_address,
        "amount": amount,
        "fee": fee,
        "nonce": nonce,
        "signature": "",
    }
    from galjoen.crypto import sign

    tx["signature"] = sign(private_hex, signing_bytes(tx))
    tx["id"] = tx_id(tx)
    return tx


def _as_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def transfer_error(tx: dict) -> str | None:
    """Structural and signature checks that do not look at balances."""

    if not isinstance(tx, dict):
        return "transaction is not an object"
    if tx.get("type") != "transfer":
        return "only transfers belong in the mempool"
    if not is_address(tx.get("from", "")) or not is_address(tx.get("to", "")):
        return "address must be 64 hex characters"
    if tx["from"] == tx["to"]:
        return "sender and recipient are the same"
    if not _as_int(tx.get("amount")) or tx["amount"] <= 0:
        return "amount must be a positive integer"
    if not _as_int(tx.get("fee")) or tx["fee"] < 0:
        return "fee must be a non-negative integer"
    if not _as_int(tx.get("nonce")) or tx["nonce"] < 0:
        return "nonce must be a non-negative integer"
    signature = tx.get("signature") or ""
    if not isinstance(signature, str) or not verify(tx["from"], signature, signing_bytes(tx)):
        return "bad signature"
    if tx.get("id") != tx_id(tx):
        return "transaction id does not match its contents"
    return None
