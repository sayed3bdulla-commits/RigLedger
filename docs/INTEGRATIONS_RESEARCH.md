# Integration research (verified sources)

Researched 2026-10-29. Every endpoint below was read from the platform's own published
documentation. Kryptex bans addresses after bursts of refused requests: never probe it in a loop.

## Clore.ai

Sources:
- API reference (official GitBook): https://docs.clore.ai/dev/reference/api-reference.md
- Full docs export: https://docs.clore.ai/llms-full.txt (sections "Endpoints", "Host fees")

Facts:
- Base URL `https://api.clore.ai`, auth header **`auth: <API key>`** (not `Authorization: Bearer`).
  API key is created in the Clore.ai web dashboard (account → API).
- Rate limit: **1 request/second per key**. Response `code` 5 = rate limit exceeded.
- Every response carries `code`: 0 OK, 1 DB error, 2 invalid input, 3 invalid token,
  4 invalid endpoint, 5 rate limit, 6 see `error` field.
- Host-side endpoints we will use (read-only):
  - `GET /v1/my_servers` → `servers[]` with `name`, `connected`, `visibility`, `pricing`
    (**price per day**, keyed by currency), `online`, `min_spot_pricing` (per day), `specs`
    (`gpu`, `gpuram`, `cpu`, `ram`, `disk`, `net`...). While an order is active also:
    `remaining_time` (rental end, **ms epoch**), `rental_state` (`none|partial|full`),
    `rented_gpus`, `total_gpus`, `rented_price_by_currency`.
  - `GET /v1/server_config` with JSON body `{"server_name": ...}` → `config.id`, `config.mrl`
    (max rental hours), `config.rental_status` (0 not rented, 1 spot, 2 on-demand,
    3 fixed-USD), `config.tenants[]` (`rental_type`, `currency`, `price`, `remaining_time`,
    `gpu_count`), plus the rental-state fields above.
  - `GET /v1/wallets` → `wallets[]` with `name`, `balance`, `withdrawal_fee`.
- `GET /v1/my_orders` lists orders **we placed as a renter** — it is NOT host rental history.
- Host fees (docs "Host fees"): base marketplace fee on-demand 10% (5% hoster share),
  spot 2.5% (1.25% hoster share); extra 15% hoster fee when renter pays in BTC/USDT/USDC
  (0% for CLORE), reducible by PoH / MFP Lock. Settlement computed in CLORE.

Consequences for the design:
1. **Prices are per day.** A Clore "3.65" must never be read as USD/hour; the normaliser
   converts per-day → per-hour explicitly (`app/core/units.py`).
2. **No documented host earnings-history endpoint.** The web dashboard shows "earnings
   history", but no API route for it is documented. Therefore:
   - Rental *intervals* are reconstructed from hourly snapshots of `my_servers` /
     `server_config` (observed start = first snapshot seen rented, end = `remaining_time`
     or first snapshot seen not rented). These are labelled **observed / estimated**.
   - Revenue from snapshots × price is an **estimate**, never "actual".
   - **Actual** Clore revenue comes from (a) a CSV import of the dashboard's earnings history,
     and/or (b) reconciled wallet balance deltas. Both are stored with their source and are
     mutually exclusive in recognition (no double counting).
3. Effective fee depends on currency + PoH/MFP status, so the fee rate is a per-device
   configurable setting with the documented defaults, not a hard-coded constant.

## Kryptex Pool

Source: official OpenAPI spec https://pool.kryptex.com/openapi.yaml (linked from
https://pool.kryptex.com/api). Public, **no API key** — data is keyed by wallet address
(or the email used as mining identifier).

Endpoints we will use (all GET, `{coin}` e.g. `btc`, `etc`, `rvn`...):
- `/{coin}/api/v1/miner/balance/{address}` → `total`, `threshold`, `reached_pct`,
  `unconfirmed`, `confirmed`  (= pool-side unpaid balance).
- `/{coin}/api/v1/miner/payouts/{address}?page=N` → paginated `results[]` of
  `date` (unix), `received`, `txid`, `status`  (= money sent to the wallet; `txid` is the
  natural dedupe key).
- `/{coin}/api/v1/miner/payouts/{address}/stats` → `paid`, `unpaid`, `reward.week`, `reward.month`.
- `/{coin}/api/v1/miner/reward-chart/{address}` → 31 days of `date`, `reward`
  (= pool-credited earnings per day).
- `/{coin}/api/v3/miner/workers/{address}` → `results[]` of `worker`, `scheme`,
  `hashrate`, `shares`, `last_share`.
- `/{coin}/api/v1/miner/chart/{address}/{worker}?days=N` → `timestamp`, `hashrate`, `shares`.
- `/{coin}/api/v1/pool/info` → `fee`, `fee_type` (`pps+|prop|solo`), `minpay`, ...
- `/api/v1/coin/{coin}/info` → `algo`; `/api/v1/coin/{coin}/price/chart?time_range=day`.
- `/api/v1/net/stats/{coin}` → network hashrate / difficulty.

Not provided by the spec: temperatures, fan speeds, power draw, accepted/rejected share
*rates* per worker, per-worker earnings. Hashrate unit is not stated in the spec; the
connector confirms units against a live response before trusting them.

Consequences:
- Reward-chart rewards (credited) and payouts (paid to wallet) are **the same money at
  two stages**. The accounting engine recognises exactly one of them per device/period
  according to the device's recognition method (`device_rates.mining_recognition`), so the same
  money is never counted twice.
- Unpaid balance is shown as "pending", not revenue.

## Hardware telemetry

Neither platform documents GPU temperature / fan / power endpoints. Telemetry comes from an
agent running `nvidia-smi --query-gpu=... --format=csv` on each machine (NVIDIA's official
tool), posting to `/api/telemetry` every minute with a per-machine token. A machine gets its
token by running the panel's install command, which carries a one-time code. ASICs are read on
the LAN instead (cgminer API on port 4028, or IceRiver's web page).

## FX rates

USD is the base currency. The local currency (any currency, or USD only) is chosen in Settings ›
General and stored under the token `LOCAL`; its rate to USD is typed there or read once a day
from open.er-api.com (`GET https://open.er-api.com/v6/latest/USD`, no key). How it is stored:
[DATABASE.md](DATABASE.md#local-currency). Crypto→USD prices (CLORE, BTC, mined coins) need a
price source; Kryptex exposes `/api/v1/coin/{coin}/price/chart` for coins it pools. The source
used is recorded with every converted amount.

## Salad

Salad (salad.com) rents a gaming PC's GPU by the hour through its Windows-only chef app.
Design decision: Salad's chef terms (§6, item 19) forbid automated use of the site, so **the panel never signs in to
Salad, never keeps a Salad cookie and never calls an account endpoint**. What Salad paid is
the owner's own entry of the app's lifetime earnings («إجمالي الأرباح», USD), for the whole
account or for one machine (`services/salad.py`).

The one call is Salad's public demand monitor, which needs no login and says nothing about
the owner:

- `GET https://app-api.salad.com/api/v2/demand-monitor/gpu` → a JSON array, one row per GPU
  class: `name` ("NVIDIA GeForce RTX 3090"), `displayName` (may end in a space),
  `demandTier` (`low` | `mid` | `high`), `demandTierName`, `utilizationPct` (can pass 100:
  184 seen), `variantNames[]` (other names paid as this class, e.g. the 4070's
  "RTX 4070 SUPER"; may hold an empty string), `recommendedSpecs.ramGb` (system RAM),
  `earningRates{avgEarningRate, top25PctEarningRate, minEarningRate, maxEarningRate}`
  (USD an hour, long floats: read as Decimal). Laptop GPUs and Ti/SUPER cards are classes
  of their own. A sample reply is kept in `backend/tests/salad_demand.json`.
- Read by the sync pass (when market reading is on) on a client of its own (project
  User-Agent, no cookies), never twice within 55 minutes (the pass runs every 15 minutes),
  every row stored as sent (`salad_demand_samples`), kept 400 days. A failure is logged
  and left behind; it never stops the pass.
- Our card models are matched to a class by model number and Ti/SUPER/XT/Laptop words
  (`integrations/salad.py::match`); a machine's busy hours after the last entry are
  valued at its class's latest `avgEarningRate` as a labelled estimate, replaced by the
  owner's next entry.
