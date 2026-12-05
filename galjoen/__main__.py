"""Start a Galjoen node.

    python -m galjoen
    python -m galjoen --seeds 203.0.113.10:9473 --public-addr 203.0.113.20:9473
"""

from __future__ import annotations

import argparse
import asyncio

from galjoen.config import API_PORT, P2P_PORT
from galjoen.node import Node


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a Galjoen node. The native coin is Galjoen (GALJ)."
    )
    parser.add_argument("--data", default="data", help="directory for the chain, wallet, and peers")
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="address to bind the peer port (default: all interfaces)",
    )
    parser.add_argument("--p2p-port", type=int, default=P2P_PORT, help="port other nodes connect to")
    parser.add_argument("--api-port", type=int, default=API_PORT, help="port for the HTTP API")
    parser.add_argument(
        "--api-host",
        default="127.0.0.1",
        help="address to bind the HTTP API (default: 127.0.0.1, this machine only)",
    )
    parser.add_argument(
        "--public-addr",
        default="",
        help="host:port other people should dial, for example 203.0.113.5:9473",
    )
    parser.add_argument(
        "--seeds",
        default="",
        help="comma-separated peer addresses to dial on startup",
    )
    parser.add_argument(
        "--mine",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="mine blocks with this machine (default: on). Use --no-mine to disable.",
    )
    parser.add_argument(
        "--api-token",
        default="",
        help="if set, spend routes also accept this value in the X-Api-Token header",
    )
    args = parser.parse_args()
    seeds = [part.strip() for part in args.seeds.split(",") if part.strip()]
    node = Node(
        data_dir=args.data,
        host=args.host,
        p2p_port=args.p2p_port,
        api_port=args.api_port,
        public_addr=args.public_addr,
        seeds=seeds,
        mine=args.mine,
        api_token=args.api_token,
        api_host=args.api_host,
    )
    try:
        asyncio.run(node.serve_forever())
    except KeyboardInterrupt:
        print("\nstopping", flush=True)


if __name__ == "__main__":
    main()
