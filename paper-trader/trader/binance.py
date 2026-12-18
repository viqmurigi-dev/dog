"""Minimal Binance spot market-data client (public endpoints, no keys). Tries several hosts and sticks with the first
one that answers (GitHub runners are US-based, where api.binance.com returns HTTP 451)."""
import json, os, sys, time, urllib.request, urllib.error, urllib.parse
from .config import CANDLE

DEFAULT_BASES = ['https://data-api.binance.vision', 'https://data.binance.com', 'https://api.binance.com']
STABLES = ('USDC', 'FDUSD', 'TUSD', 'DAI', 'USDP', 'EUR', 'GBP', 'BUSD', 'USDE', 'PYUSD', 'AEUR', 'USD1', 'XUSD')
LEV_SUFFIX = ('UP', 'DOWN', 'BULL', 'BEAR')
LEV_UNDERLYING = {'BTC', 'ETH', 'BNB', 'XRP', 'ADA', 'LTC', 'LINK', 'DOT', 'EOS', 'TRX', 'XLM', 'BCH', 'XTZ', 'SXP',
                  'FIL', 'AAVE', 'SUSHI', '1INCH', 'UNI', 'DOGE', 'AVAX', 'MATIC', 'SOL', 'ETC', 'THETA', 'VET',
                  'EGLD', 'ZEC', 'KNC', 'BZRX', 'YFI', 'COMP', 'SUN', 'LUNA'}


def usable_symbol(s):
    if not s.endswith('USDT'):
        return False
    base = s[:-4]
    if any(base.startswith(x) for x in STABLES):
        return False
    return not any(base.endswith(suf) and base[:-len(suf)] in LEV_UNDERLYING for suf in LEV_SUFFIX)


class Binance:
    def __init__(self, bases=None, pause=0.03):
        env = os.environ.get('BINANCE_BASE_URLS')
        self.bases = bases or ([b.strip().rstrip('/') for b in env.split(',') if b.strip()] if env else DEFAULT_BASES)
        self.i = 0
        self.pause = pause

    def _get(self, path, params=None):
        q = '?' + urllib.parse.urlencode(params) if params else ''
        last = None
        for attempt in range(len(self.bases) * 3 + 3):
            base = self.bases[self.i % len(self.bases)]
            try:
                req = urllib.request.Request(base + path + q, headers={'User-Agent': 'paper-trader/1.0'})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode())
                time.sleep(self.pause)
                return data
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (418, 429):
                    time.sleep(min(float(e.headers.get('Retry-After', 5)), 60))
                elif e.code in (403, 451, 404):
                    print(f'[binance] {base} -> HTTP {e.code}, trying next host', file=sys.stderr)
                    self.i += 1
                else:
                    time.sleep(1 + attempt)
            except Exception as e:
                last = e
                self.i += 1 if attempt % 2 else 0
                time.sleep(1 + attempt)
        raise RuntimeError(f'Binance request failed: {path} ({last})')

    def ticker_24hr(self):
        return self._get('/api/v3/ticker/24hr')

    def depth(self, symbol, limit=100):
        return self._get('/api/v3/depth', {'symbol': symbol, 'limit': limit})

    def klines(self, symbol, interval, start_ms=None, limit=1000):
        p = {'symbol': symbol, 'interval': interval, 'limit': limit}
        if start_ms is not None:
            p['startTime'] = int(start_ms)
        out = []
        for r in self._get('/api/v3/klines', p):
            out.append((int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])))
        return out

    def klines_range(self, symbol, interval, start_ms, now_ms):
        """All candles with open time >= start_ms (including the still-forming one), paged."""
        step = CANDLE if interval == '5m' else 86_400_000
        rows, cur = [], int(start_ms)
        while cur <= now_ms:
            page = self.klines(symbol, interval, cur, 1000)
            if not page:
                break
            rows += page
            cur = page[-1][0] + step
            if len(page) < 1000:
                break
        return rows
