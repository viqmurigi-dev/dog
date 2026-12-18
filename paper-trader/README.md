# Momentum-pump short — paper trader

Runs every hour on GitHub Actions. No real orders, no API keys. It scans Binance spot 5m candles, applies the
regime rules, opens/closes **simulated** 3x isolated shorts, compounds from $100 and sends ntfy alerts.

## Strategy (same as the backtest)
* Signal: 5m candle with price <= $10, 24h quote volume >= $5M, move >= 10% (5m/15m/1h/4h) and volume >= +1000% vs its
  recent norm; only the first such candle when none occurred in the previous 24h.
* Daily regime (completed days only): BTC vs its 50-day average, and breadth20 (% of coins above their 20-day average).
  * **Rule A**: BTC < 50d avg and breadth20 < 40 -> short, close after 72h.
  * **Rule B**: BTC >= +10% over 50d avg, coin prior-7d move <= 11.1%, coin 24h volume <= $12M -> short, close after 24h.
  * Otherwise no trade. No stop-loss; the timer is the exit.
* Account: $100, margin = 5% of the **current** balance per trade, 3x isolated, max 20 open, liquidation at
  +33.3% - 0.5% against you (whole margin lost), 0.40% round-trip cost in the model PnL.

## Hourly wake-up and backfill
`.github/workflows/paper-trader.yml` fires at minute 5 of every hour. GitHub cron can be late or skip runs, so the bot
does not look "at the last hour": it stores `next_t` (the next unprocessed 5m candle) and each run processes **everything
since then** (up to 96h, `MAX_BACKFILL_HOURS`): missed signals are entered at their historical next-candle open, exits and
liquidations are replayed from candle highs/closes, balance and PnL are updated, alerts say "(backfilled, N min late)".
Tested: one run after a multi-day gap produces exactly the same trades and balance as hourly runs.

## Fill-quality measure
For every entry and timer exit the bot reads the live order book (`/depth`) and records what a market order of that size
would fill at:
* `slip` = book VWAP vs mid (spread + depth impact) — the true taker slippage;
* `gap` = book VWAP vs the model price (next-candle open / timer-candle close). This also contains the time lag
  (shown as `*_lag_min` in `state/trades.csv`), so only fills with lag <= 15 min are "clean".

The daily message prints `slip + fee (0.045%) per side` against the 0.20% per-side budget behind the backtest's 0.40%
round trip and says OK / ABOVE BUDGET. "Model PnL" is the backtest-style number that drives the compounding;
"realistic PnL" uses the observed book fills + fees.
**Caveat:** an hourly bot enters up to an hour after the signal, so a real hourly trader would get worse prices than the
model. The `gap` average tells you how much; if it is large, real execution needs a faster loop than hourly.

## Setup (10 minutes)
1. Create a new **private** GitHub repository and upload everything in this folder (keep the `.github` folder).
2. ntfy: install the ntfy app, subscribe to a long random topic name (e.g. `pump-bot-8f3k29x1`).
3. Repo -> Settings -> Secrets and variables -> Actions -> **New repository secret**: name `NTFY_TOPIC`, value = your topic.
   (Only if you self-host/protect ntfy: `NTFY_SERVER`, `NTFY_TOKEN`.)
4. Repo -> Settings -> Actions -> General -> Workflow permissions -> **Read and write permissions** -> Save.
5. Actions tab -> enable workflows -> run **check-api** (Run workflow). It must print `ticker ok / klines ok / depth ok`.
   If it fails with HTTP 451/403 on every host, Binance blocks GitHub's IPs: tell me and we switch the data source
   (the host list is `BINANCE_BASE_URLS`, comma separated).
6. Run **paper-trader** manually once. You get "Paper trader started". It starts at the current candle (no history),
   then runs by itself every hour.
7. Watch: `state/state.json` (balance, open trades, stats) and `state/trades.csv` (every closed trade with fill data).

## Alerts
* **SHORT SYMBOL - Rule X taken**: entry, margin, notional, liquidation price, exit time.
* **Open trades (n)**: every hour while positions are open: estimated PnL (after costs) and time left per trade.
* **CLOSED SYMBOL +/-$**: reason (TIMER/LIQ), final PnL, balance.
* **Daily PnL**: first run after 00:00 UTC (03:00 Nairobi): yesterday's realized PnL, trades, balance, today's
  regime/rule, all-time stats, fill check.

## Settings (env in the workflow)
`START_CAPITAL` (100), `MAX_BACKFILL_HOURS` (96), `ONGOING_EVERY_HOURS` (1). Strategy constants: `trader/config.py`.
To restart from scratch delete `state/state.json` and `state/trades.csv`.

## Tests
`python tests/test_trader.py` (needs the backtest_*.py files in the parent folder or `BACKTEST_DIR`; the liquidation/timer
test runs without them).

## Not modelled
Funding payments, whether the coin has a perpetual contract to short, real queue/latency, GitHub downtime beyond 96h.
Paper results are a check on the backtest, not a promise. Alerts are not advice.
