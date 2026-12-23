"""Scanner: port of build_candidates + qual(up_only) + sticky from the backtest. Pure functions, no I/O."""
from .config import *


class Series:
    __slots__ = ('t0', 'n', 'o', 'h', 'l', 'c', 'q', 'cs')


def make_series(rows):
    """rows: [(ts_ms, o, h, l, c, quote_vol)] -> regular 5m grid; gaps filled flat with zero volume."""
    if len(rows) < 10:
        return None
    rows = sorted(rows)
    t0 = rows[0][0]
    n = (rows[-1][0] - t0) // CANDLE + 1
    o = [0.0] * n; h = [0.0] * n; l = [0.0] * n; c = [0.0] * n; q = [0.0] * n
    k, prev = 0, rows[0][4]
    for ts, ro, rh, rl, rc, rq in rows:
        i = (ts - t0) // CANDLE
        if i < k:
            continue
        while k < i:
            o[k] = h[k] = l[k] = c[k] = prev
            k += 1
        o[i], h[i], l[i], c[i], q[i] = ro, rh, rl, rc, rq
        prev = rc
        k = i + 1
    cs = [0.0] * (n + 1)
    acc = 0.0
    for i in range(n):
        acc += q[i]
        cs[i + 1] = acc
    s = Series()
    s.t0, s.n, s.o, s.h, s.l, s.c, s.q, s.cs = t0, n, o, h, l, c, q, cs
    return s


def changes(s, t):
    price = s.c[t]
    return ((price / s.o[t] - 1) * 100, (price / s.o[t - 2] - 1) * 100,
            (price / s.o[t - 11] - 1) * 100, (price / s.o[t - 47] - 1) * 100)


def gate_screen(rows_o_c, ts_from, ts_to):
    """Cheap pre-screen on raw rows: does any candle in [ts_from, ts_to] move >= MOVE_PCT on some window?"""
    s = make_series(rows_o_c)
    if s is None:
        return False
    lo = max(47, (ts_from - s.t0) // CANDLE)
    for t in range(lo, min(s.n - 1, (ts_to - s.t0) // CANDLE) + 1):
        if s.c[t] <= MAX_PRICE and max(changes(s, t)) >= MOVE_PCT:
            return True
    return False


def scan(s, ts_from, ts_to, last_qual_ts=None):
    """Signals for candles with open time in [ts_from, ts_to]. Candles from ts_from-24h are also evaluated so the
    sticky 'no qualifying candle in the prior 24h' rule is exact. Returns (signals, new_last_qual_ts)."""
    o, c, cs = s.o, s.c, s.cs
    i_from = (ts_from - s.t0) // CANDLE
    i_to = min((ts_to - s.t0) // CANDLE, s.n - 2)
    last = last_qual_ts if last_qual_ts is not None else -10 ** 18
    out = []
    for t in range(max(WARM, i_from - DAY), i_to + 1):
        vol24 = cs[t + 1] - cs[t + 1 - DAY]
        if vol24 < MIN_VOL24:
            continue
        price = c[t]
        if price > MAX_PRICE:
            continue
        ch = changes(s, t)
        if max(abs(x) for x in ch) < MOVE_PCT or max(ch) < MOVE_PCT:
            continue
        vmax = None
        for wi, (w, fl) in enumerate(zip(WINS, FLOORS)):
            if wi not in VOL_WINDOWS:
                continue
            cur = cs[t + 1] - cs[t + 1 - w]
            avg = (cs[t + 1 - w] - cs[t + 1 - w - LOOK * w]) / LOOK
            if cur >= fl and avg > 0:
                v = (cur / avg - 1) * 100
                vmax = v if vmax is None else max(vmax, v)
        if vmax is None or vmax < VOL_PCT:
            continue
        ts = s.t0 + t * CANDLE
        if ts - last > DAY * CANDLE:
            if t >= i_from:
                i0 = t - 47
                vol_x = None
                avg1h = (cs[t - 11] - cs[t - 251]) / 20
                if avg1h > 0:
                    vol_x = (cs[t + 1] - cs[t - 11]) / avg1h
                out.append({'t': ts, 'price': price, 'vol24_m': vol24 / 1e6, 'ch': ch, 'vmax': vmax,
                            'prior7d': (o[i0] / o[i0 - 2016] - 1) * 100, 'move4h': (c[t] / o[i0] - 1) * 100, 'vol_x': vol_x})
        last = ts
    return out, (last if last > -10 ** 17 else None)
