"""Fixed rules of the Galjoen chain.

Every node has to use these same numbers. If you change them, you are
starting a different chain, and nodes that still have the old numbers
will refuse your blocks.

The native coin is Galjoen, ticker GALJ. Amounts inside the protocol
are integers of the smallest unit (1 GALJ = 10**8 units), the same idea
as satoshis. The HTTP API converts those units to decimal GALJ strings.
"""

from __future__ import annotations

TOKEN_NAME = "Galjoen"
TOKEN_SYMBOL = "GALJ"
COUNTRY_CODE = "ZA"
# Dichistius capensis, South Africa's national fish.
SPECIES = "Dichistius capensis"
DECIMALS = 8
ATOMIC = 10**DECIMALS

# Fair launch. Block 0 pays nobody. Every coin is a mining reward.
# 100 GALJ per block, then half of that every 100,000 blocks, until the
# reward rounds down to zero. See scheduled_mined_supply() for the sum.
INITIAL_REWARD = 100 * ATOMIC
HALVING_INTERVAL = 100_000

# How hard a new block is, measured as leading zero bits of the header
# hash. 20 bits is a fraction of a second on a laptop; the node raises
# the number toward a 20 second gap. Genesis uses 0 so every node can
# rebuild block 0 without mining.
INITIAL_BITS = 20
MIN_BITS = 12
MAX_BITS = 28
TARGET_SECONDS = 20
ADJUST_EVERY = 10

# 2026-12-05 00:00:00 UTC. Fixed so every node builds the same genesis.
GENESIS_TIMESTAMP = 1796428800

# Written into the genesis header. The chain id is the hash of that
# header, so this name is part of what old nodes fail to match. The
# earlier laptop chain used a public genesis key and a different header.
NETWORK_ID = "galjoen-fair-1"

# 64 hex zeros. Block 0 names this address and pays it nothing. It is not
# a key, and no private key for it (or for any other address) is in this
# repository. Coins exist only after a miner finds a block.
BURN_ADDRESS = "0" * 64

# Bumped so a node still running the premine demo disconnects on hello,
# even before the chain-id check. Fair-launch nodes speak version 2.
PROTOCOL_VERSION = 2
P2P_PORT = 9473
API_PORT = 9474
MAX_PEERS = 12
MAX_BLOCK_TXS = 100
MAX_MESSAGE_BYTES = 2_000_000


def block_reward(height: int) -> int:
    """New GALJ created by the block at this height, before the supply cap.

    Block 0 pays nothing. Later blocks sit in eras of HALVING_INTERVAL.
    Era 0 (heights 1 through 100,000) pays INITIAL_REWARD, era 1 pays half
    of that, and so on, using integer division (a right shift).
    """

    if height <= 0:
        return 0
    era = (height - 1) // HALVING_INTERVAL
    return INITIAL_REWARD >> era


def scheduled_mined_supply() -> int:
    """Sum of block_reward over every height that still pays something.

    The initial reward is 100 * 10**8 = 10,000,000,000 atomic units, and
    its binary popcount is 11. The sum of a number plus every right shift
    until zero is 2n - popcount(n):

        2 * 10,000,000,000 - 11 = 19,999,999,989 atomic units

    That is one block from each era. Each era is 100,000 blocks, so the
    mined supply is

        19,999,999,989 * 100,000 = 1,999,999,998,900,000 atomic units
        = 19,999,999.989 GALJ

    which is 0.011 GALJ under 20,000,000. The shortfall is those 11 bits
    that integer halving drops. Era 33 pays 1 atomic unit per block. Era
    34 pays nothing. There is no premine, so this sum is the max supply.
    """

    total = 0
    reward = INITIAL_REWARD
    while reward > 0:
        total += reward * HALVING_INTERVAL
        reward >>= 1
    return total


MINED_SUPPLY = scheduled_mined_supply()
# No premine. Block 0 adds zero. Every coin in MAX_SUPPLY is a block reward.
MAX_SUPPLY = MINED_SUPPLY


def token_meta() -> dict:
    """Facts written into the genesis header and returned by GET /info."""

    return {
        "token_name": TOKEN_NAME,
        "token_symbol": TOKEN_SYMBOL,
        "country_code": COUNTRY_CODE,
        "species": SPECIES,
        "decimals": DECIMALS,
        "network_id": NETWORK_ID,
        "genesis_allocation": 0,
        "max_supply": MAX_SUPPLY,
    }


def format_coin(atomic: int) -> str:
    """Turn an atomic amount into a plain decimal string, without trailing zeros."""

    sign = "-" if atomic < 0 else ""
    atomic = abs(int(atomic))
    whole, frac = divmod(atomic, ATOMIC)
    if frac == 0:
        return f"{sign}{whole}"
    text = f"{frac:0{DECIMALS}d}".rstrip("0")
    return f"{sign}{whole}.{text}"


def parse_coin(value) -> int:
    """Accept '1', '1.5', or an int number of whole GALJ. Rejects atomic floats."""

    if isinstance(value, bool) or value is None:
        raise ValueError("amount must be a whole number of GALJ or a decimal string")
    if isinstance(value, int):
        if value < 0:
            raise ValueError("amount cannot be negative")
        return value * ATOMIC
    text = str(value).strip()
    if not text or text.startswith("-"):
        raise ValueError("amount cannot be negative")
    if "." not in text:
        if not text.isdigit():
            raise ValueError("amount is not a number")
        return int(text) * ATOMIC
    whole, frac = text.split(".", 1)
    if whole == "":
        whole = "0"
    if not whole.isdigit() or not frac.isdigit() or len(frac) > DECIMALS:
        raise ValueError("amount has too many decimal places")
    frac = frac.ljust(DECIMALS, "0")
    return int(whole) * ATOMIC + int(frac)
