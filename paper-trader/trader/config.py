"""All strategy constants in one place. They mirror the backtest (backtest_leverage.py / backtest_screen_ta.py)."""
import os

CANDLE = 300_000                     # 5m in ms
DAY = 288                            # candles per day
WINS = (1, 3, 12, 48)                # 5m / 15m / 1H / 4H volume windows
FLOORS = (50_000, 100_000, 300_000, 1_000_000)
LOOK = 20
WARM = max(14 * DAY, LOOK * 48 + 48) + 49       # candles of history a coin needs (backtest: 14 days)

# scanner (up_only, sticky)
MOVE_PCT = 10.0
VOL_PCT = 1000.0
MAX_PRICE = 10.0
MIN_VOL24 = 5_000_000

# rules
BREADTH_MAX = 40.0                   # rule A: BTC < 50d avg and breadth20 < 40
BULL_THR = 0.10                      # rule B: BTC >= +10% over its 50d avg
B_PRIOR7D_MAX = 11.1                 # rule B coin filters
B_VOL24M_MAX = 12.0
HOLD = {'A': 864, 'B': 288}          # candles: 72h / 24h, timer exit, no stop

# account (isolated margin)
LEV = 3
STAKE_PCT = 0.05                     # margin per trade = 5% of CURRENT balance (compounding)
MAX_OPEN = 20
MAINT = 0.005
COST = 0.004                         # backtest round-trip cost on notional
FEE_SIDE = 0.00045                   # taker 0.05% with BNB discount, used only for the 'realistic' PnL
SIDE_BUDGET_PCT = 0.20               # backtest budget per side (0.10 fee + 0.10 slippage)
LIQ_THR = 1.0 / LEV - MAINT

CAPITAL0 = float(os.environ.get('START_CAPITAL', '100'))
MAX_BACKFILL_H = int(os.environ.get('MAX_BACKFILL_HOURS', '96'))
POOL_MIN_VOL = 2_000_000             # loose pool on current 24h volume (signals need 5M at signal time)
POOL_MAX_PRICE = 20.0
BREADTH_POOL_VOL = 300_000
ONGOING_EVERY_H = int(os.environ.get('ONGOING_EVERY_HOURS', '1'))
CLEAN_LAG_MIN = 15
