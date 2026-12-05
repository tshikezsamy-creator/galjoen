# Galjoen

**Experimental open-source software; GALJ is not for sale, has no monetary value, and is not an investment.**

Galjoen is a small proof-of-work blockchain you can run on your own computer. The native coin is **Galjoen (GALJ)**, named for *Dichistius capensis*, South Africa's national fish. Nodes mine blocks, check them, pass them to peers, and move GALJ from one address to another.

There is no exchange in this project, no premine, and no faucet. Block 0 pays nobody. Every coin is created when someone mines a block.

## The coin

| | |
| --- | --- |
| Name | Galjoen |
| Symbol | GALJ |
| Country code | ZA |
| Species | Dichistius capensis |
| Decimals | 8 (1 GALJ = 100,000,000 units) |
| Network | `galjoen-fair-1` |
| Chain id | `f539db5aa23b1e66454e383435a7f697dd47c94992ce526ddfac78854d97ee91` |
| Block 0 | Pays nobody. Supply starts at zero. |
| Block reward | 100 GALJ, then half of that every 100,000 blocks |
| Max supply | 19,999,999.989 GALJ |

The chain id is the hash of the genesis block. `GET /info` prints it as `chain_id`. A node from the earlier laptop chain, which paid a public genesis key in block 0, has a different hash and will not connect. Delete any old `data/` directory before starting this software.

Heights 1 through 100,000 pay 100 GALJ each (10,000,000 GALJ). The next 100,000 pay 50, then 25, and so on. The reward is an integer count of the smallest unit, so each halving drops the remainder. That remainder is 11 units across the whole schedule, which is 0.011 GALJ. The last era that pays anything pays 1 unit per block. The era after that pays nothing. The sum of every reward is 19,999,999.989 GALJ, and that is the maximum supply. The arithmetic is written above `scheduled_mined_supply()` in `galjoen/config.py`.

A block is valid only if it links to its parent, the proof of work is strong enough, the transactions are signed, and nobody spends more GALJ than they have. If two valid branches exist, the node switches to the longer one.

## Install

The source is at [github.com/tshikezsamy-creator/galjoen](https://github.com/tshikezsamy-creator/galjoen).

```bash
git clone https://github.com/tshikezsamy-creator/galjoen.git
cd galjoen
```

You need Python 3.10 or newer. The only third-party package is `cryptography`.

### macOS and Linux

From this folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

If `python3 -m venv` fails on Debian or Ubuntu, install `python3-venv` and run it again. On an Intel Mac, the pin in `requirements.txt` keeps pip on a wheel that does not need a compiler.

`./run.sh` does the same setup and then starts a node. Extra flags are passed through:

```bash
./run.sh --seeds SEED_ADDRESS:9473
```

### Windows

From this folder, in PowerShell or Command Prompt:

```bat
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

`run.sh` is a bash script. On Windows, start the node with `python -m galjoen` as shown below.

## Run a node

macOS or Linux:

```bash
./run.sh
```

Windows, or any system, from this folder with the virtualenv active:

```bat
python -m galjoen
```

Leave that terminal open. The node listens on:

- peer-to-peer, TCP **9473**, on all interfaces (`0.0.0.0`)
- HTTP API, port **9474**, on **127.0.0.1** only

Other machines can reach the peer port. They cannot reach the API unless you change `--api-host`. The API can spend the wallet file on this computer, so leave it on localhost. To read it from another machine, use an SSH tunnel to `127.0.0.1:9474` rather than opening the port.

In another terminal:

```bash
curl -s http://127.0.0.1:9474/info
curl -s http://127.0.0.1:9474/wallet
```

`/wallet` prints this node's address. The matching private key is written to `data/wallet.json` the first time the node starts. That file is the only copy. It is not in the source. Back it up if you want to keep using the same address. Do not commit it, and do not send it to anyone.

Mining is on by default. The first block is often found within a few seconds. Later blocks aim for about a 20 second gap. `--no-mine` follows the chain without mining.

## Join with --seeds

A second computer, or a second terminal with its own data directory and ports:

```bash
python -m galjoen --data data-peer --p2p-port 9475 --api-port 9476 \
  --seeds SEED_ADDRESS:9473
```

Replace `SEED_ADDRESS` with the seed node's public host or IP. `--seeds` is a comma-separated list of `host:port` values. On startup the new node dials them, checks the network id and the chain id, and downloads blocks it does not have yet.

Add `--public-addr YOUR.PUBLIC.IP:9475` if other people should be able to dial this node back. Without it, this node can still dial out, sync, and mine.

The address format is `host:port` with a single colon. Use an IPv4 address or a domain name. For IPv6, point a domain name at the machine and use that.

## Mine

Mining starts with the node. The reward goes to the address in `data/wallet.json`. Watch the terminal for a line like `mined block 1`. Then:

```bash
curl -s http://127.0.0.1:9474/balance/YOUR_64_HEX_ADDRESS
```

The JSON field `galj` is the balance in GALJ. `atomic` is the same amount in the smallest unit.

## Send coins

`POST /tx` signs a transfer with this node's wallet. It answers on localhost only.

```bash
curl -s -X POST http://127.0.0.1:9474/tx \
  -H 'Content-Type: application/json' \
  -d '{"to":"THEIR_64_HEX_ADDRESS","amount":"1","fee":"0.01"}'
```

The transfer waits in the mempool until a block includes it. `GET /tx/<id>` shows `"confirmed": true` after that. `POST /tx/raw` accepts a transfer that is already signed, which is the path another program should use.

`POST /faucet` is gone. There is no genesis balance to spend.

Useful reads: `GET /info`, `GET /balance/<address>`, `GET /block/<height>`, `GET /tx/<id>`, `GET /mempool`, `GET /peers`.

## Open a peer port

1. Note the machine's public IPv4 address.
2. Start the node so it tells peers where to dial it:

   ```bash
   python -m galjoen --public-addr YOUR.PUBLIC.IP:9473
   ```

   To use a domain, create a DNS A record and pass `--public-addr seed.example:9473`.
3. Open **TCP 9473** only. On a home router, forward external port 9473 to this computer. Do not forward 9474.
4. Other people join with `--seeds YOUR.PUBLIC.IP:9473`.

The operator checklist for the first public seed is [PUBLIC_LAUNCH.md](PUBLIC_LAUNCH.md). A one-page join site lives at [docs/index.html](docs/index.html). It uses the placeholder `SEED_ADDRESS:9473` until that host is filled in. The page is plain HTML and CSS, so GitHub Pages or Cloudflare Pages can serve the `docs/` folder with no build.

## Tests

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest tests.test_chain -v
```

## Layout

- `galjoen/config.py` — coin name, supply, ports, network id
- `galjoen/block.py` — headers, proof of work, difficulty
- `galjoen/chain.py` — balances, mempool, longest chain
- `galjoen/p2p.py` — peer connections and sync
- `galjoen/api.py` — HTTP API
- `galjoen/node.py` — mining loop and startup
- `docs/index.html` — static join page
- `PUBLIC_LAUNCH.md` — steps for the person running the first seed node

## License

[MIT](LICENSE).
