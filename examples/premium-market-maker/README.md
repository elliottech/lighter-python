# Premium market maker (reference implementation)

A deliberately simple market maker for **Premium+** accounts showing exchange-safe bot plumbing on Lighter:
maker-only API keys, an API key pool with `skip_nonce=1` timestamp nonces, HTTP transaction submission,
and WebSocket-driven `market_stats` + `account_market` state.

The strategy is trivial: one post-only bid `$1` below `mark_price` and one ask `$1` above `mark_price`.

> **Reference implementation for ideas and good practices.** This folder is not maintained by the
> team and is not kept backwards compatible. It is built on SDK building blocks (`SignerClient`,
> `sign_*`, the REST APIs), which are kept backwards compatible as much as possible.

Not profitable, not a strategy. Run it on testnet first.

## Good practices demonstrated

- **Maker-only API keys (`setup_keys.py`):** registers dedicated keys (indexes `>= 4`, avoiding index `0` used by the web app), verifies them with `check_client()`, and marks them maker-only via `set_maker_only_api_keys` to bypass the tx scheduler.
- **API key pool & `skip_nonce=1` (`api_key_pool.py`):** pools multiple keys in an `asyncio.Queue` with `NonceManagerType.NONE` and per-key monotonic millisecond nonces (`max(now_ms, last_nonce + 1)`), avoiding REST nonce round-trips and returning keys immediately after signing.
- **Endpoint profiles & split config (`config.py`, `.env`, `config.json`):** resolves API URL, WS URL, and chain ID from `lighter.get_endpoint_profile(...)` instead of hardcoding URLs, and keeps secrets in a `0600` `.env` (removing `LIGHTER_ETH_PRIVATE_KEY` after setup).
- **Modify instead of cancel + create (`quoter.py`):** updates resting quotes in place with `sign_modify_order`, using `server_initial + (wanted_remaining - server_remaining)` for `initial_base_amount`, monotonic millisecond `order_version`, post-only TIF, `SELF_TRADE_BEHAVIOR_REDUCE`, and market min-base / min-quote clamping.
- **Exchange-driven state & fast rollback (`account_state.py`, `quoter.py`, `ws_feed.py`):** tracks open orders by `order_index` from `account_market` snapshots/updates (adopting existing orders on startup and cancelling extras), keeps in-flight state in `Quoter`, rolls back immediately on `account_tx` failures (with a 10s timeout fallback), and resets state on WS reconnect.
- **Clean shutdown (`main.py`):** drains any in-flight `Quoter.step()` submission before sending an immediate `cancel_all_orders` and waits for orders to clear before exiting.

---

## 1. Folder layout

```
examples/premium-market-maker/
├── README.md            # this file
├── .env.example         # template for secrets (committed, no real values)
├── .env                 # real secrets (gitignored, never committed)
├── config.json          # non-secret settings (market_index, order_size, spread_usd)
├── setup_keys.py        # one-time: create + register API keys, mark them maker-only, write .env
├── config.py            # loads .env + config.json, resolves the endpoint profile & market meta
├── api_key_pool.py      # API key pool, monotonic timestamp nonces, HTTP send_tx, auth tokens
├── account_state.py     # open orders from account_market/<market>/<account>
├── quoter.py            # the strategy: mark_price ± spread_usd, create vs modify
├── ws_feed.py           # subscription WS for market_stats + account_market
└── main.py              # startup checks, wiring, graceful shutdown
```

**Quickstart**

```bash
cd examples/premium-market-maker
cp .env.example .env && chmod 600 .env  # fill in LIGHTER_ENV and LIGHTER_ETH_PRIVATE_KEY
python setup_keys.py                    # registers API keys, marks them maker-only, writes .env
python main.py                          # edit config.json first if needed
```

---

## 2. Config

Two files, split by whether the value is secret:

- **`.env`** (copy of `.env.example`, gitignored): `LIGHTER_ENV` (`mainnet | testnet | robinhood | robinhood_testnet`) and `LIGHTER_ETH_PRIVATE_KEY` (only needed by `setup_keys.py`; delete it after setup). `setup_keys.py` writes `LIGHTER_ACCOUNT_INDEX`, `LIGHTER_API_KEY_START`, and `LIGHTER_API_PRIVATE_KEYS`.
- **`config.json`**: `market_index` (`4095` is ETH on testnet; set `0` for ETH on mainnet), `order_size`, and `spread_usd`.

---

## 3. One-time setup & maker-only API keys (`setup_keys.py`)

1. Resolves the lowest `account_index` for `LIGHTER_ETH_PRIVATE_KEY` via `accounts_by_l1_address`.
2. Creates and registers `NUM_API_KEYS = 4` keys starting at `API_KEY_START = 10` (`>= 4` is required for maker-only keys; avoids index `0` used by the web app).
3. Waits 10s and verifies all keys with `check_client()`.
4. Marks those key indexes as **maker-only** via `AccountApi.set_maker_only_api_keys(...)`.
   - Maker-only keys bypass the tx scheduler for lower latency on zero-delay maker/cancel/modify txs.
   - Requires a **Premium+** account when sending txs (Standard accounts get rejected); non-maker txs with non-zero delay are also rejected.
   - `set_maker_only_api_keys` replaces the account's full maker-only list (pass `[]` to clear) and can be called at most once per hour.
5. Writes `LIGHTER_ACCOUNT_INDEX`, `LIGHTER_API_KEY_START`, and `LIGHTER_API_PRIVATE_KEYS` into `.env`.

---

## 4. API key pool, nonces & HTTP tx submission (`api_key_pool.py`)

- All keys live in an `asyncio.Queue` with `SignerClient(..., nonce_management_type=NonceManagerType.NONE)`.
- Each tx is signed with `skip_nonce=1` and a per-key monotonic millisecond timestamp:
  `nonce = max(int(time.time() * 1000), key.last_nonce + 1)`.
- Keys are returned to the queue immediately after signing and submitted over HTTP via `SignerClient.send_tx(...)`. (Per-key WebSocket tx submission can be swapped in later if lower transport latency is needed.)
- `verify_keys()` runs `check_client()` at startup so misconfigured keys fail fast.
- `create_auth_token()` signs short-lived auth tokens locally (no nonce consumed) for the private `account_market` subscription.

---

## 5. State, quoting, WS feed & shutdown (`account_state.py`, `quoter.py`, `ws_feed.py`, `main.py`)

- **`ws_feed.py`** opens one auto-reconnecting subscription WebSocket for `market_stats/<market>` (`mark_price`), authenticated `account_market/<market>/<account>` (own open orders), and authenticated `account_tx/<account>` (failed tx notifications), resetting state on disconnect.
- **`account_state.py`** mirrors exchange-confirmed open orders (`ServerOrder`).
- **`quoter.py`** tracks in-flight order states via `OrderStatus` (`OPEN`, `CREATING`, `MODIFYING`, `CANCELING`), rolls back immediately on `account_tx` failures (with a 10s deadline fallback), cancels extra open orders beyond 1 bid / 1 ask, and quotes `mark_price ± spread_usd` concurrently using `ORDER_TIME_IN_FORCE_POST_ONLY`, `SELF_TRADE_BEHAVIOR_REDUCE`, market min-base/min-quote clamping, modify initial-size math (`server_initial + (wanted_remaining - server_remaining)`), and monotonic millisecond `order_version`.
- On `SIGINT`/`SIGTERM`, `main.py` sends an immediate `cancel_all_orders`, waits up to 5s for orders to clear, and closes the client.
