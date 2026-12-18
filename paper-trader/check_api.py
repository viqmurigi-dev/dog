"""Quick reachability test: python check_api.py  (the workflow 'check' run uses the same client)."""
from trader.binance import Binance
b = Binance()
t = b.ticker_24hr()
print('ticker ok:', len(t), 'symbols via', b.bases[b.i % len(b.bases)])
k = b.klines('BTCUSDT', '5m', None, 5)
print('klines ok:', k[-1])
d = b.depth('BTCUSDT', 5)
print('depth ok:', d['bids'][0], d['asks'][0])
