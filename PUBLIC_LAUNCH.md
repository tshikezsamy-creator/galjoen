# Public launch steps

For the person who runs the seed node. This resets the existing Mac node onto the fair-launch chain and publishes the `galjoen/` folder as the root of a new public GitHub repository.

Do this yourself. Do not change the visibility of the current Origin repository. Do not deploy this from these steps. The new GitHub repository is a separate place for the source.

Branch with the fair launch: `cursor/galjoen-fair-launch-0cea`

What changed, so the old data directory cannot be reused:

- Block 0 pays nobody. The public genesis seed is gone. There is no faucet.
- Network id: `galjoen-fair-1`. Protocol version: 2.
- Chain id (genesis hash): `f539db5aa23b1e66454e383435a7f697dd47c94992ce526ddfac78854d97ee91`
- Max supply: 19,999,999.989 GALJ, all of it from mining.

Experimental open-source software; GALJ is not for sale, has no monetary value, and is not an investment.

## 1. Reset the Mac node

Stop the node that is already running. In its terminal, press Ctrl-C and wait until the process exits. Quit any second terminal that was started with another `--data` directory.

In the checkout that contains the `galjoen` folder:

```bash
git fetch origin
git checkout cursor/galjoen-fair-launch-0cea
git pull origin cursor/galjoen-fair-launch-0cea
cd galjoen
rm -rf data data-peer
```

`rm -rf data` is the chain reset. The old files are the premine chain. This software refuses to open them, because the genesis hash no longer matches, and it will not spend a genesis key because that key is not in the source. Deleting `data/` also deletes `data/wallet.json`. Copy that file somewhere else first only if you still want the old address for your own notes. It has no balance on the new chain.

Confirm the source has no key material before you start:

```bash
git grep -n GENESIS_SEED || echo "no genesis seed"
```

Start the node once, still without a public address, and read the banner:

```bash
./run.sh
```

In a second terminal:

```bash
curl -s http://127.0.0.1:9474/info
```

Stop the node again (Ctrl-C) after you see all of these:

- `network_id` is `galjoen-fair-1`
- `chain_id` is `f539db5aa23b1e66454e383435a7f697dd47c94992ce526ddfac78854d97ee91`
- `genesis_allocation` is `0`
- `max_supply` is `19999999.989`
- the log line `genesis: block 0 pays nobody`
- the log line `api: http://127.0.0.1:9474/info`

## 2. Port-forward TCP 9473 only

Find the Mac's public IPv4 address from the router's WAN or Internet status page. That is `<public-ip>` below. A LAN address such as `192.168.x.x` is not it.

On the router, add one port forward:

| Field | Value |
| --- | --- |
| Protocol | TCP |
| External port | 9473 |
| Internal port | 9473 |
| Internal host | the Mac's LAN address |

Do not add a rule for **9474**. That port is the HTTP API. This build binds it to `127.0.0.1` by default, and it must stay off the internet. It can spend `data/wallet.json`.

If the macOS firewall is on (System Settings → Network → Firewall), allow incoming connections for the Python process on 9473 only. Do not add 9474.

From a phone that is not on the same Wi-Fi, or from any other network:

```bash
nc -vz <public-ip> 9473
nc -vz <public-ip> 9474
```

The first command should connect. The second should fail or time out. If 9474 connects, remove that forward before you tell anyone the seed address.

## 3. Start with --public-addr

On the Mac, from the `galjoen` folder, with `<public-ip>` replaced by the address from the step above:

```bash
./run.sh --public-addr <public-ip>:9473
```

Leave that terminal open. The banner should include `advertise <public-ip>:9473`.

`--seeds` is for everyone else. They run the same software and join with:

```bash
python -m galjoen --seeds <public-ip>:9473
```

A second machine of your own is the right first peer. Give it a different `--data` directory. When `curl -s http://127.0.0.1:9474/info` on both machines shows the same `height` and the same `chain_id`, the seed is up.

Then replace the placeholder in the join page. In `docs/index.html`, replace every `SEED_ADDRESS` with `<public-ip>` (or with a domain that has an A record pointing at it). The page should show `<public-ip>:9473` before you publish it. Do not leave the word `SEED_ADDRESS` in the copy you expect people to run.

## 4. Publish galjoen/ as its own public repository

Create a new empty public repository on GitHub. Do not add a README, license, or .gitignore there. The files in this folder are the root of that repository. Do not change the visibility of the Origin monorepo, and do not push the monorepo's other folders (`web/`, `api/`) to the public repository.

Do not copy `data/`, `.venv/`, or any `wallet.json`. Both methods below export tracked source only.

`GALJOEN_LAUNCH.md` is an unpublished draft for you, not the public explanation. Delete it from the export before the first push if you do not want that draft in the public repository. README.md, docs/index.html, and this file are the ones people should follow. The join page and the README already say GALJ is not for sale.

### Option A: git subtree split

This keeps the folder's older commits. Those commits still contain the retired public genesis seed. That seed cannot spend anything on this chain, because block 0 pays nobody and the seed is not used. If the public repository should not contain that seed even in history, use option B instead. Option B exports only this commit.

From the monorepo root (the directory that contains `galjoen/`, not from inside it), on `cursor/galjoen-fair-launch-0cea`:

```bash
git subtree split --prefix=galjoen -b galjoen-public-split
```

Clone that branch into an empty directory so the monorepo checkout stays as it is. Replace `/path/to/monorepo` with the absolute path of the checkout:

```bash
rm -rf /tmp/galjoen-public
git clone --branch galjoen-public-split --single-branch /path/to/monorepo /tmp/galjoen-public
cd /tmp/galjoen-public
ls README.md LICENSE docs/index.html galjoen/config.py
test ! -e data/wallet.json && test ! -d data
git remote remove origin
git remote add origin git@github.com:OWNER/galjoen.git
git push -u origin galjoen-public-split:main
```

Replace `OWNER/galjoen` with the new repository. The files at the root of `main` should be `README.md`, `LICENSE`, `docs/`, and the `galjoen` package. Not the monorepo.

### Option B: copy the folder

From the monorepo root:

```bash
rm -rf /tmp/galjoen-public
mkdir /tmp/galjoen-public
git archive --format=tar HEAD:galjoen | tar -C /tmp/galjoen-public -x
cd /tmp/galjoen-public
test ! -e data/wallet.json && test ! -d data
git init
git add .
git status
git commit -m "Galjoen fair-launch source"
git remote add origin git@github.com:OWNER/galjoen.git
git branch -M main
git push -u origin main
```

`git status` before the commit should not list `wallet.json` or `data/`. If it does, stop and delete those files. They are covered by `.gitignore` when they sit in this folder, and `git archive` does not export ignored files.

### The join page

In the GitHub repository settings, set Pages to deploy from the `main` branch, folder `/docs`. Cloudflare Pages can use the same folder with no build command and no output directory other than `docs`. The site is `docs/index.html` plus the CSS inside it. There is no build step.

Read the published page once. It should show the disclaimer, the seed `host:9473`, and the command that uses `--seeds`. It should not describe GALJ as a way to make money.
