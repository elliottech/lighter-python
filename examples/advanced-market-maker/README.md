# Advanced market maker (reference implementation)

A deliberately simple market maker that shows how a bot should talk to Lighter.
The strategy is trivial: one bid `$1` below the best bid and one ask `$1` above the best ask.
The point is the plumbing; every practice here is taken from `go-mm`, Lighter's production market maker.

> **Reference implementation for ideas and good practices.** This folder is not maintained by the
> team and is not kept backwards compatible. It is built on SDK building blocks (`SignerClient`,
> `sign_*`, `WsClient`, the REST APIs), which are kept backwards compatible as much as possible.

Not profitable, not a strategy. Run it on testnet first.

---

## 1. Folder layout

```
examples/advanced-market-maker/
├── README.md            # this file
├── .env.example         # template for secrets (committed, no real values)
├── .env                 # real secrets (gitignored, never committed)
├── config.example.json  # non-secret settings (committed)
├── setup_keys.py        # one-time: create + register API keys, write them to .env
├── config.py            # loads .env + config.json, resolves the endpoint profile
├── api_key_pool.py      # API keys, nonces, one tx WS per key
├── tx_ws.py             # send-only WS: jsonapi/sendtx, request ids, pending map
├── order_book.py        # in-memory book from order_book/<market>
├── account_state.py     # own orders + position from account_market/<market>/<account>
├── quoter.py            # the strategy: BBO ± $1, create vs modify
└── main.py              # wiring, startup checks, shutdown
```

**Quickstart**

```bash
cd examples/advanced-market-maker
cp .env.example .env               # fill in LIGHTER_ENV and LIGHTER_ETH_PRIVATE_KEY
python setup_keys.py               # registers API keys and writes them into .env
cp config.example.json config.json # adjust market_index, order_size, spread_usd
python main.py
```

**Files**

| File | What it holds | Lines |
| --- | --- | --- |
| `config.py` | load `.env` + `config.json`, endpoint profile, market metadata | 109 |
| `setup_keys.py` | resolve account index, create + register keys, `check_client()` | 120 |
| `api_key_pool.py` | `asyncio.Queue` pool, timestamp nonce, startup key check, auth token | 114 |
| `tx_ws.py` | one WS per key: request ids, pending map, ping, reconnect | 173 |
| `order_book.py` | snapshot + deltas, gap check, best bid/ask without own orders | 93 |
| `account_state.py` | own orders (`server` + `in_flight`), simplified rollback, fills, position | 201 |
| `quoter.py` | BBO ± `spread_usd`, create vs modify, modify size math, `order_version` | 228 |
| `main.py` | subscription WS, startup order, cancel all on exit | 164 |
| **Total Python** | | **1,202** |

About 50 of those lines are the strategy (target prices). The rest is the plumbing every bot needs.

---

## 2. Config

Two files, split by whether the value is secret.

**`.env.example`** (committed; you fill in two values and copy it to `.env`, which the repo `.gitignore` already ignores):

```
# SDK profile name: mainnet | testnet | robinhood | robinhood_testnet
LIGHTER_ENV=testnet
# only needed by setup_keys.py; delete it after setup
LIGHTER_ETH_PRIVATE_KEY=
```

`setup_keys.py` then appends what the bot needs:

```
LIGHTER_ACCOUNT_INDEX=12345
LIGHTER_API_KEY_START=10
LIGHTER_API_PRIVATE_KEYS=0xabc...,0xdef...,0x123...,0x456...   # keys 10, 11, 12, 13
```

**`config.json`** (copy of `config.example.json`, nothing secret, only the strategy):

```json
{
  "market_index": 0,
  "order_size": 0.01,
  "spread_usd": 1.0
}
```

**Environment**

- The env lives in `.env`, next to the keys, because API keys are registered on one env and are useless on another.
- `LIGHTER_ENV=testnet` picks a built-in `EndpointProfile` (`lighter.get_endpoint_profile(name)`): API URL, WS URL and chain id come from the SDK, nothing to type.
- A new env (e.g. devnet) gets a profile in `lighter/endpoint_profiles.py`, not URLs in `.env`.
- The bot only ever sees the resolved profile, so no code is environment-specific.

**Account index**

- `setup_keys.py` always resolves it from the ETH key: `accounts_by_l1_address(address)`, lowest sub-account index (the master account). This is what `system_setup.py` and go-mm (`lighter.FetchAccountIndex`) do.
- It writes the result into `.env`. The bot only reads `LIGHTER_ACCOUNT_INDEX`; it never needs the ETH key.

**Rules**

- The ETH (L1) private key is only used by `setup_keys.py` to register API keys. The bot itself never needs it.
- Never log private keys or auth tokens.
- Use API key indexes that are not used by the web app or other bots (do not use 0).
- One running process per API key (see nonces below).

---

## 3. One-time setup (`setup_keys.py`)

Same flow as `examples/system_setup.py`, with two constants at the top: `API_KEY_START = 10` and `NUM_API_KEYS = 4`.

1. Read `LIGHTER_ENV` and `LIGHTER_ETH_PRIVATE_KEY` from `.env`; resolve the account index (see above).
2. For each index from `API_KEY_START` to `API_KEY_START + NUM_API_KEYS - 1`: `lighter.create_api_key()` → `(private_key, public_key)`.
3. Register each public key: `client.change_api_key(eth_private_key, new_pubkey, api_key_index)`.
4. Wait a few seconds, then `client.check_client()` to confirm the server has the new keys.
5. Append `LIGHTER_ACCOUNT_INDEX`, `LIGHTER_API_KEY_START` and `LIGHTER_API_PRIVATE_KEYS` to `.env`.

go-mm equivalent: `keychain/setup.go` (`deriveWallet`, registers only missing keys, rate-limited).

---

## 4. Startup workflow (`main.py`)

```mermaid
flowchart TD
    A[Load .env + config.json, resolve endpoint profile] --> B[SignerClient with all API keys]
    B --> C[Verify every key: check_client]
    C --> D[Build API key pool]
    D --> E[Open one send-only tx WS per key]
    E --> F[Create auth token]
    F --> G[Subscribe order_book/market and account_market/market/account]
    G --> H[Load snapshots: book, own orders, position]
    H --> I[Quote loop]
```

**Verify keys before trading.** `check_client()` compares the public key derived from each local private key with the one registered on the server. If any key does not match, exit. Trading with a wrong key only produces signature errors later.

go-mm equivalent: `apiKey.verifyPrivateKey` in `marketadapter/zklighter/api_key.go`.

---

## 5. API key pool (`api_key_pool.py`)

- All keys go into an `asyncio.Queue`.
- To send a tx: take a key from the queue → build nonce → sign → send on that key's WS → put the key back.
- The key goes back **after sign + send**, not after the exchange confirms. Signing takes about 2 ms, so with 4 keys the pool is almost never empty.
- Each key owns its own nonce counter and its own WS connection.

Why a pool: every tx on one key needs a unique, increasing nonce. Several keys let several txs be signed and sent in parallel.

go-mm equivalent: `apiKeyPool` and `getFreeApiKey()` in `marketadapter/zklighter/api_key.go`.

---

## 6. Nonces: `skip_nonce=1` + millisecond timestamps

Every tx is signed with `skip_nonce=1` and:

```python
nonce = max(int(time.time() * 1000), key.last_nonce + 1)
key.last_nonce = nonce
```

- **`skip_nonce=0` (default):** the server requires `nonce == expected`. One lost or rejected tx breaks every later tx on that key until you re-fetch the nonce.
- **`skip_nonce=1`:** the server accepts any `nonce >= expected` and moves `expected` to `nonce + 1`. Gaps are fine.
- **Timestamp nonce:** no `get_nonce` call at startup, and after a crash or restart the new timestamp is already above anything the old process used.
- **`last_nonce + 1`:** covers two txs in the same millisecond and the clock stepping backwards.

Use `SignerClient(..., nonce_management_type=NonceManagerType.NONE)` and pass `nonce=` and `skip_nonce=1` yourself on every `sign_*` call.

**Caveats**

- Never share one API key between two processes; the one with the slower clock gets rejected.
- Once a key uses timestamp nonces, keep using `skip_nonce=1` on it.

go-mm equivalent: `apiKey.getOps()` in `marketadapter/zklighter/api_key.go` (`var skipNonce = uint8(1)`).

---

## 7. One WebSocket per API key (`tx_ws.py`)

The API server processes messages from one WS connection one after another. If every tx went over one connection, a slow tx would delay all others. One connection per key lets txs from different keys be handled in parallel.

Each tx WS is **send-only** (no subscriptions):

```json
{
  "type": "jsonapi/sendtx",
  "data": {
    "id": "<unique request id>",
    "tx_type": "<tx_type from sign_*>",
    "tx_info": { "...signed tx json..." }
  }
}
```

- Generate a unique `id` per request (for example `uuid4().hex[:20]`) and store it in the pending map (section 9). The response carries the same `id`.
- Answer `ping` with `pong`, or the server drops idle connections.
- Reconnect automatically on close.
- **On disconnect, fail every pending request on that connection.** The replies are lost, so those orders must be rolled back or re-checked, never left pending forever.

Keep subscriptions (`order_book`, `account_market`) on a separate connection.

**Later (not in the first version): server `shutdown` message.** Before an API server restarts it sends `{"type": "shutdown", "close_in_ms": N}` and closes the WS 5 to 14 s later (`zklighter-perps` `streamhandler.go`, `Drain`). The first version treats it like any disconnect: fail pending, clear state, reconnect. Later: open the replacement connection before the old one closes. `lighter/ws_client.py` already calls `on_shutdown(close_in_ms)`.

go-mm equivalent: `apiKeyWsConn` in `marketadapter/zklighter/api_key_ws_conn.go`.

---

## 8. Auth token: what it is for

An auth token is a short string signed by one of your API keys:
`{deadline}:{account_index}:{api_key_index}:{signature}`.

- Created locally with `client.create_auth_token_with_expiry(...)`. No network call.
- **Not a transaction:** it does not use or change any nonce.
- Needed to read **private** data:
  - WS channel `account_market/<market>/<account>` (own orders, trades, position);
  - private REST endpoints such as active orders.
- Not needed to send txs; each tx carries its own signature.
- It expires; create a fresh one on every (re)subscribe. go-mm creates a 1-hour token from the first pool key each time.
- This token has full account privileges. Do not log it or share it. For read-only dashboards use a scoped read-only token instead (see `examples/read-only-auth`).

go-mm equivalent: `apiKeyPool.createAuthToken()` in `marketadapter/zklighter/api_key.go`, used in `order_store.go` and `watcher.go`.

---

## 9. Map of in-flight txs

go-mm keeps two maps:

| Map | Key | Holds | File |
| --- | --- | --- | --- |
| `apiKeyWsConn.pendingByReqID` | WS request id | callback + tx hash, until the API server replies | `marketadapter/zklighter/api_key_ws_conn.go` |
| `TxStore.pendingByHash` | tx hash | status, send time, API key, rollback function | `marketadapter/zklighter/tx_store.go` |

The PoC keeps one dict per tx WS:

```python
pending[request_id] = PendingTx(
    tx_hash=tx_hash,
    client_order_index=coi,
    kind="create" | "modify" | "cancel",
    sent_at=time.monotonic(),
    on_failure=rollback,
)
```

- API server reply with an error, or WS disconnect → call `on_failure` (put the order back to its previous state).
- API server reply OK → remove from `pending`; the order update then arrives on `account_market`.
- No reply within 10 seconds → treat as failed and let the next `account_market` snapshot decide the real state.

**API accepted ≠ executed.** The API server can accept a tx that later fails at execution (for example not enough balance). go-mm handles that from the execution status (`docs/TX_APP_ERRORS.md`). The PoC relies on `account_market`: if an order the bot thinks it created never shows up there, it is dropped.

---

## 10. In-memory order book (`order_book.py`)

- Subscribe `order_book/<market_index>` (no auth needed).
- The first message (`subscribed/order_book`) is a full snapshot. Later ones (`update/order_book`) carry only the changed price levels, each with its new total size; size `0` means the level is gone. `lighter/ws_client.py` already applies them (`update_order_book_state`).
- `order_book/<market>` sends a diff at most every 50 ms (`@tier2` = 250 ms, `@tier3` = 5 s, `@live` = every change, no `begin_nonce`).
- Gap check: each update's `begin_nonce` must equal the previous message's `nonce`. If not, an update was missed: resubscribe and rebuild from the new snapshot. `ws_client.py` does not check this today.
- **Best bid/ask without your own orders.** Subtract your own order's remaining size from the level at its price before taking the best level. Otherwise, when the book is thin and your bid becomes the best bid, the bot quotes `$1` below itself and walks down the book.
- No heartbeat: a quiet book sends nothing. Use WS ping/pong to know the connection is alive, not book age.
- On disconnect, drop the book and quote nothing until the new snapshot arrives.

go-mm prices from its own predictor, not from the Lighter book. The PoC uses the book to stay self-contained.

---

## 11. Own orders and position (`account_state.py`)

Subscribe `account_market/<market>/<account>` with the auth token. It carries own orders, trades and the position.

Each own order keeps two things: what the exchange last reported (`server`) and whether a tx is in flight (`in_flight`):

```python
TrackedOrder(
    client_order_index,          # our id; we pick it
    is_ask,
    server,                      # ServerOrder (last confirmed price, sizes, order_index, version) or None
    in_flight,                   # True while waiting for account_market to confirm
    in_flight_kind,              # "create" | "modify" | "cancel" | None
    wanted_order_version,        # for matching modify confirmations
)
```

- **Optimistic update:** set `in_flight = True` when a tx is sent, before the exchange answers.
- **Simplified rollback (`on_tx_failed`):** on any failure (sign error, API error, WS drop, 10 s timeout), clear `in_flight` so we fall back to `server`; if `server is None` (failed create), remove the order.
- **Server update:** when `account_market` reports the order, update `server` and clear `in_flight` (or remove it when filled or canceled).
**Status transitions** (same as go-mm `state.go` and `market.go`):

| Status | Set when | Becomes `open` when | On failure (send error, API error, WS drop, timeout) |
| --- | --- | --- | --- |
| `opening` | create is sent | first `open` update for that `client_order_index` | remove the order from state |
| `modifying` | modify is sent; `wanted_*` and `wanted_order_version` saved | `open` update whose `order_version == wanted_order_version` | back to `open` with the last server price and size |
| `canceling` | cancel is sent | (it is removed on the `canceled` update) | back to `open` |

- **No create/modify races:** the quoter never modifies or cancels an order before its `open` update arrives, so a modify or cancel can never reach the exchange before its create (see section 12).
- **Terminal statuses:** `filled`, `canceled`, `canceled-post-only`, `canceled-self-trade` and the other `canceled-*` ones remove the order.
- **Fills during a modify:** while `modifying`, reduce the wanted size by any new fill so the next modify starts from the right amount.
- While any order is not `open`, the quoter sends nothing for that side (section 12).
- go-mm also compares local and server orders over REST every 5 seconds and stops after 30 seconds of mismatch (`watcher.go`). The PoC can add this later.

- **Fills:** use the server's filled amount, never `initial - remaining`. On cancel the exchange sets remaining to 0, so `initial - remaining` reports the whole unfilled size as a fill.
- **Position:** take it from `account_market`, do not compute it from fills.
- **On `account_market` disconnect:** clear all state and wait for the new snapshot. Never quote from state you are not sure about.

go-mm equivalent: `state.go`, `order_store.go`; REST reconciliation in `watcher.go`.

---

## 12. Quoting: when to create, when to modify (`quoter.py`)

One order per side. On every book or account update:

```
target_bid = best_bid - spread_usd    # spread_usd = 1.0 by default
target_ask = best_ask + spread_usd    # best_* exclude your own orders (section 10)
```

Round both to the market's price tick, then per side:

| Situation | Action |
| --- | --- |
| No own order on that side | **create** (post-only limit) |
| Order is `open` and its price differs from the target | **modify** |
| Order is `opening`, `modifying` or `canceling` | wait, send nothing |

**How often it modifies.** There is no timer. The bot reacts to book updates, which come at most every 50 ms, and each side has at most one tx in flight; while it waits for the exchange's update, new targets are ignored and the next update recomputes them. So a busy market gives at most about one modify per side per book update. Subscribe `order_book@tier2` (250 ms) instead to slow it down.

**Why modify instead of cancel + create:** one tx instead of two, the order keeps its id, and there is never a moment with no quote on the book.

**Modify rules**

- **Size is the initial size, not the remaining size.** To keep `wanted` remaining:
  `new_initial = server_initial + (wanted_remaining - server_remaining)`.
- Round price to the tick and size to the lot; bump size up to the market minimum base and quote amount, or the modify is rejected.
- Skip the modify if price and size are unchanged after rounding.
- Send an **`order_version`** that always increases (go-mm uses microseconds since a fixed epoch). Any key in the pool can sign a modify, so two modifies can reach the exchange out of order; the exchange drops the one with the lower version.
- Only requote when **no** own order is `opening`, `modifying` or `canceling`. Changing one side while the other is still in flight can cross your own orders.

**Order settings**

- `time_in_force = ORDER_TIME_IN_FORCE_POST_ONLY` so a quote never takes liquidity by accident.
- `self_trade_behavior_mode = SELF_TRADE_BEHAVIOR_REDUCE`: if your own orders cross, the exchange cancels the incoming one instead of trading with yourself, and no fill is reported.
- Pick a unique `client_order_index` per order; it is how creates, modifies and cancels refer to the order before the exchange id is known.

**Races between keys.** Txs from different API keys have no order guarantee on the exchange. If a modify or cancel is sent while its create is still in flight, it can execute first, do nothing, and leave the order stuck in `modifying` or `canceling`. go-mm sends modifies on `opening` orders, so it has to repair this when the create's first update arrives (`docs/ZKLIGHTER_ADAPTER.md`, `docs/TX_APP_ERRORS.md`). The PoC avoids it: it waits for the `open` update before touching an order.

go-mm equivalent: `getCreateOrderTx` and `getEditOrderTx` in `marketadapter/zklighter/market.go`, `batch.go`.

---

## 13. Shutdown

On Ctrl-C or any fatal error:

1. Stop quoting.
2. Send `cancel_all_orders(time_in_force=CANCEL_ALL_TIF_IMMEDIATE, ...)` for the account.
3. Wait for `account_market` to show no open orders (with a timeout), then close all WS connections.

Later (not in the first version): a scheduled cancel-all renewed every few seconds, so orders are cancelled even if the process dies without running this step. go-mm does this in `apiKeyPool.work()`.

---

## 14. Exchange best practices checklist

- Config has no secrets; secrets are in a gitignored `.env`.
- Keys are verified against the server before trading.
- One process per API key; several keys in a pool.
- `skip_nonce=1` with millisecond timestamp nonces; no `get_nonce` calls.
- One send-only WS per API key; subscriptions on a separate connection.
- Every request has an id; pending requests fail on disconnect.
- Auth token only for private reads; never logged.
- State is rebuilt from snapshots after any disconnect.
- Modify instead of cancel + create; initial-size math, minimums, monotonic `order_version`.
- Post-only quotes and `SELF_TRADE_BEHAVIOR_REDUCE`.
- Fills from the server's filled amount.
- Cancel everything on shutdown.

---

## 15. go-mm files to read

| Topic | File |
| --- | --- |
| Overview | `marketadapter/zklighter/README.md` |
| Key pool, nonce, auth token | `marketadapter/zklighter/api_key.go` |
| Tx WS per key | `marketadapter/zklighter/api_key_ws_conn.go` |
| Batch send path | `marketadapter/zklighter/batch.go` |
| Create / modify / cancel | `marketadapter/zklighter/market.go` |
| Pending tx tracking | `marketadapter/zklighter/tx_store.go` |
| Own orders, position | `marketadapter/zklighter/state.go`, `order_store.go` |
| REST reconciliation | `marketadapter/zklighter/watcher.go` |
| Keys and secrets | `keychain/keychain.go`, `keychain/setup.go` |
| Lessons learned | `docs/ZKLIGHTER_ADAPTER.md`, `docs/TX_APP_ERRORS.md`, `docs/WEBSOCKETS.md` |
