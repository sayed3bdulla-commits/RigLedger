# Accounting rules

Code: `backend/app/services/{settings,ownership,accounting,distribution,partner_price,electricity_bill}.py`.
Tests: `backend/tests/test_accounting.py`, `backend/tests/test_partners_api.py`.
All amounts are `Decimal` and stored at 8 decimal places. Rounding happens only when
numbers are displayed.

## Ownership

- Ownership is defined **per asset**: a whole device, a single GPU card, or a shared-capital pool.
- An ownership **version** gives every partner's percentage from a date onward. It must
  add up to exactly 100 and is stored with up to 6 decimal places.
  - **Agreed percentages** (`fixed_percent`): entered by the partners as-is.
  - **By contributions** (`contribution`): each partner's % = their contribution to that
    asset ÷ all contributions to that asset × 100, counting contributions up to the
    effective date. Rounding to 6 decimals uses largest-remainder, so the total stays
    exactly 100 (for example 33.333334 + 33.333333 + 33.333333).
- Contributions are never edited. A correction is a new row that points to the original
  and can't push it below zero. Every change is written to the audit log.

## Daily device profit and loss (`daily_device_pnl`, one row per device per day)

A day is an accounting day in the panel's time zone (any IANA zone; UTC on a new install unless
the installer wrote the machine's zone), starting at the configured hour (00:00 by default).
Hours that haven't happened yet are never counted.

| Column | How it is computed |
|---|---|
| Rental hours | Union of the device's rentals (cancelled ones excluded) within the day. Overlapping or re-reported rentals count once. |
| Mining / downtime hours | Seen in hourly status snapshots (`running`; `stopped` or offline). Rental time takes precedence. With no snapshots the value is 0 and the row is flagged; it is never guessed. |
| Revenue (gross) | Every revenue record overlapping the day, pro-rated by the overlap, in USD. A record's own USD value is used if stored, otherwise the FX rate in force at the end of its period. With no rate the record is skipped and flagged. Actual and estimate go in separate columns. Estimates replaced by actual data are ignored. Mining is never estimated from a hashrate any more; days booked before that was removed keep what they had. |
| Mining revenue (actual) | Taken from **one** source only, chosen per device (`device_rates.mining_recognition`): pool-reported earnings, wallet payouts, or documented manual entries. Records from the other sources appear in `inputs.not_recognized` and are never added. Wallet payouts are always shown in `mining_payouts_received` for reconciliation. |
| Fees | Fees on actual records (`fees`) and on estimates (`fees_estimate`), kept separately. |
| Electricity | Measured kWh comes from telemetry where samples exist: each sample lasts until the next one, gaps over 10 minutes count as missing, and the last sample counts for one sampling interval. Rental and mining time without samples uses the rated watts for that mode × hours (`energy_kwh_estimated`). Cost = kWh × the tariff in force that day. Not charged when the device's platform revenue is already net of electricity. With no tariff the cost is 0 and the row is flagged. |
| Other expenses | That day's expenses: device-only, split equally between devices active that day, split by device cost, or custom weights. Shared-pool expenses go to the pool asset instead (see below). |
| Mining not yet confirmed | Design decision: it arrives anyway, so it counts. For each device-day, whatever the pool's balance growth shows beyond the confirmed reward for that day. It sits in its own column (`mining_revenue_unconfirmed`), is marked on screen, and shrinks to nothing as the reward comes in, so the same money is never counted twice. Not used for a device counted by wallet payouts. |
| Opening Clore balance | Design decision: what the wallet held at its first reading is income of the rented machine, shared by that project's ownership, with no electricity against it. It's counted once and later increases on top, so the two add up to the wallet. It's left out of any per-hour rental rate, since it wasn't earned in the hours counted there. Each amount is valued at its own moment, so the dollars can differ slightly from the wallet at today's price. |
| Partner shares | Income and platform fees go by ownership. Electricity and expenses come off every partner of the asset equally, however much each put in (design decision). A partner with their own electricity price (for one project or all of theirs, USD or the local currency) pays their equal part of the asset's kWh at that price instead of their part of the real cost, from the day it is set; the gap is charged to nobody, so the others' figures and the project's electricity cost don't move. A partner's net is their share before costs, less their part. Under the `carry_forward` loss policy the amount held back stays by ownership. |
| Paid | The "paid" button records what a partner is owed as settled, one row per project, sharing a reference so it's undone as one. Rows are voided, never deleted. Electricity payments are recorded the same way per project; the cost is already off profit, so they only track what's left to pay. |
| Net (actual) | rental actual + mining actual + mining not yet confirmed − fees − electricity − expenses. This is what is shared between partners. |
| Net (estimate) | rental estimate + mining estimate − estimated fees − electricity − expenses (a projection only, never distributed) |

Each row stores `inputs`: the records it used, their fractions and USD values, rental
ids, rate and tariff ids, expense shares and flags. Recomputing a day rewrites the row
instead of duplicating it. `is_final` is false until 2 days after the day ends, because
platform data can arrive late.

## Distribution (`partner_allocations`)

1. A device's daily result goes to its cards first: a card with its own asset receives
   1/N of the device result (N = cards installed that day). The rest goes to the device
   asset. A partner who funded one card gets nothing from other devices.
2. Shared-pool expenses are charged to the pool asset's owners.
   A project's real electricity bill: on the bill's last day, the gap between the bill and the
   panel's figure for its period is charged (or credited, when the bill is lower) to the partners
   ticked on it, by their share of the project.
3. Each asset's result is split by the ownership version in force that day, using
   largest-remainder at 8 dp, so partner amounts add up exactly to the asset amount.
4. **Realized** rows (from actual results) and **estimated** rows are separate. Only
   realized rows count toward balances.
5. Loss policy (`app_settings.loss_policy`):
   - `allocate`: partners share a negative day by ownership.
   - `carry_forward`: no distribution until that asset's earlier losses are recovered.
6. A device without an asset, or an asset without an ownership version, is **not
   distributed**. The recompute result lists it under `unallocated`, and the UI warns.

## Balances

balance owed = Σ realized net allocations − Σ withdrawals, paid distributions and
settlements, excluding voided ones. A transaction is voided with a reason, never deleted.
Estimated net is shown next to it for comparison only.

## Recompute

`POST /api/accounting/recompute {"from","to"}` (at most 400 days) runs the device P&L and
then the distribution for each day, in date order (carry-forward depends on earlier
days). It is idempotent and audited. Every sync pass (every 15 minutes) recomputes the recent
days by itself.
