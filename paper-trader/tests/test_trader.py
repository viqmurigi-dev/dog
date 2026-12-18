"""Offline tests: mock Binance built from synthetic candles.
 1. scanner == backtest build_candidates+sticky   2. regime == backtest Market   3. engine == independent reference account sim
 4. hourly runs == one big backfill run          5. fill measure, alerts, daily message"""
import heapq, os, random, sys, copy
from types import SimpleNamespace
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
BT = os.environ.get('BACKTEST_DIR', os.path.join(HERE, '..', '..'))
sys.path.insert(0, BT)
from trader import scanner, regime, engine, config as cfg, state as st
import trader.engine as E, trader.regime as R

C, DAYMS = cfg.CANDLE, 86_400_000
try:
    import backtest_principles as bp, backtest_screen_ta as sta, backtest_short as sh, backtest_features as bf, backtest_leverage as bl
    HAVE_BT = True
except Exception as e:
    print('backtest modules not found -> reference checks skipped:', e)
    HAVE_BT = False


class Mock:
    """Serves synthetic candles up to `now`; same interface as trader.binance.Binance."""
    def __init__(self, series, btc_fn):
        self.series, self.btc_fn, self.now = series, btc_fn, 0
        self.depth_calls = 0

    def ticker_24hr(self):
        out = []
        for sym, s in self.series.items():
            i = min(s.n - 1, (self.now - s.t0) // C - 1)       # last closed candle
            out.append({'symbol': sym, 'lastPrice': str(s.c[i]), 'quoteVolume': str(s.cs[i + 1] - s.cs[max(0, i + 1 - 288)])})
        out.append({'symbol': 'BTCUSDT', 'lastPrice': '60000', 'quoteVolume': '1e9'})
        return out

    def klines_range(self, sym, interval, start, now):
        if interval == '5m':
            s = self.series[sym]
            i0, i1 = max(0, -(-(start - s.t0) // C)), min(s.n - 1, (self.now - s.t0) // C)
            return [(s.t0 + i * C, s.o[i], s.h[i], s.l[i], s.c[i], s.q[i]) for i in range(i0, i1 + 1)]
        days = {}
        if sym == 'BTCUSDT':
            for d in range(start // DAYMS, self.now // DAYMS + 1):
                days[d] = (self.btc_fn(d), 1e9)
        else:
            s = self.series[sym]
            for i in range(s.n):
                ts = s.t0 + i * C
                if ts > self.now - C:
                    break
                d = ts // DAYMS
                if d >= start // DAYMS:
                    c, q = days.get(d, (0, 0))
                    days[d] = (s.c[i], q + s.q[i])
        return [(d * DAYMS, c, c, c, c, q) for d, (c, q) in sorted(days.items())]

    def depth(self, sym, limit=100):
        s = self.series[sym]
        px = s.c[min(s.n - 1, (self.now - s.t0) // C - 1)]
        self.depth_calls += 1
        return {'bids': [[px * (1 - 0.0005 - 0.0002 * k), 50000] for k in range(20)],
                'asks': [[px * (1 + 0.0005 + 0.0002 * k), 50000] for k in range(20)]}


def build(nsym=36, days=24, seed=1):
    series = {}
    for k in range(nsym):
        a = bp.synthetic_series(random.Random(seed * 1000 + k), days, 14)
        series[f'S{k:02d}USDT'] = a
    return series


def to_scanner_series(a):
    return scanner.make_series([(a.t0 + i * C, a.o[i], a.h[i], a.l[i], a.c[i], a.q[i]) for i in range(a.n)])


def test_scanner(series):
    a = next(iter(series.values()))
    args = SimpleNamespace(D=14, max_price=10.0, min_24h=5e6, baseline_p=0.0, move=10.0, vol=1000.0)
    V = sh.make_variants(args)['up_only']
    tot = 0
    for sym, a in series.items():
        cands, _ = sta.build_candidates(a, args, random.Random(0), 5e6, 10.0)
        ref = [a.t0 + cd['t'] * C for cd in sh.sticky(cands, V)]
        s = to_scanner_series(a)
        got, _ = scanner.scan(s, s.t0, s.t0 + (s.n - 2) * C, None)
        assert [g['t'] for g in got] == ref, (sym, [g['t'] for g in got][:5], ref[:5])
        tot += len(ref)
    assert tot > 20, tot
    print(f'1 scanner == backtest: OK ({tot} signals over {len(series)} symbols)')


def btc_fn_factory(kind):
    return (lambda d: 1000.0 - 2.0 * (d - 20300)) if kind == 'down' else (lambda d: 1000.0 + 6.0 * (d - 20300))


def test_regime(series):
    d0 = next(iter(series.values())).t0 // DAYMS + 16
    btc_fn = btc_fn_factory('up')
    btc = {d: btc_fn(d) for d in range(d0 - 70, d0 + 3)}
    m = Mock(series, btc_fn); m.now = (d0 + 3) * DAYMS
    alts = {s: {r[0] // DAYMS: (r[4], r[5]) for r in m.klines_range(s, '1d', (d0 - 25) * DAYMS, m.now)} for s in series}
    mk = bf.Market(btc, {k: {d: v for d, v in x.items()} for k, x in alts.items()}, d0, d0 + 2)
    for d in range(d0, d0 + 3):
        mine, ref = regime.compute(d, btc, alts), mk.f[d]
        assert abs(mine['btc_vs50'] - ref['btc_vs50']) < 1e-12
        assert (mine['breadth20'] is None) == ('breadth20' not in ref)
        if mine['breadth20'] is not None:
            assert abs(mine['breadth20'] - ref['breadth20']) < 1e-9
    print('2 regime == backtest Market: OK', {k: round(v, 3) if v else v for k, v in mine.items()})


def reference(series, btc_fn, T_lo, T_cut):
    """Independent account simulation with the backtest's own functions."""
    args = SimpleNamespace(D=14, max_price=10.0, min_24h=5e6, baseline_p=0.0, move=10.0, vol=1000.0, maint=cfg.MAINT, cost=cfg.COST)
    V = sh.make_variants(args)['up_only']
    items = []
    syms = sorted(series)
    alts = {}
    for sym in syms:
        a = series[sym]
        days = {}
        for i in range(a.n):
            d = (a.t0 + i * C) // DAYMS
            c, q = days.get(d, (0, 0)); days[d] = (a.c[i], q + a.q[i])
        alts[sym] = days
    btc = {d: btc_fn(d) for d in range(0, 40000)}
    d_lo, d_hi = T_lo // DAYMS, (T_cut // DAYMS) + 1
    mk = bf.Market(btc, alts, d_lo, d_hi)
    for sym in syms:
        a = series[sym]
        cands, _ = sta.build_candidates(a, args, random.Random(0), 5e6, 10.0)
        for cd in sh.sticky(cands, V):
            t = a.t0 + cd['t'] * C
            if t < T_lo or t + C > T_cut:
                continue
            f = bf.coin_feats(a, cd['t'], 1)
            sig = {'prior7d': f['prior7d'], 'vol24_m': f['vol24_m']}
            rule = R.rule_for(sig, mk.get(t))
            if rule:
                items.append((t + C, sym, rule, cd['t'] + 1))
    items.sort()
    bal, heap, trades = cfg.CAPITAL0, [], []
    def settle(ts):
        nonlocal bal
        while heap and heap[0][0] <= ts:
            ex, sym, pnl, mg, ets = heapq.heappop(heap)
            bal += pnl; trades.append((sym, ets, ex, round(pnl, 9)))
    for ts, sym, rule, e in items:
        settle(ts)
        if len(heap) >= cfg.MAX_OPEN:
            continue
        mg = bal * cfg.STAKE_PCT
        if sum(h[3] for h in heap) + mg > bal + 1e-9:
            continue
        a = series[sym]
        w = bl.walk(a, e, cfg.HOLD[rule], [cfg.LIQ_THR])
        ex, pnl, liq, _ = bl.trade_result({'w': w, 'e': e, 't0': a.t0}, mg, cfg.LEV, args)
        heapq.heappush(heap, (ex, sym, pnl, mg, ts))
    settle(10 ** 18)
    return trades


def run_hourly(series, btc_fn, start, end, step_ms, offset=5 * 60_000, state=None):
    m = Mock(series, btc_fn)
    state = state or st.new_state(cfg.CAPITAL0)
    state['next_t'] = start
    state['last_daily_day'] = start // DAYMS
    trades, now = [], start + offset
    while now <= end:
        m.now = now
        out = engine.run(state, m, now)
        trades += out['trades']
        now += step_ms
    return state, trades, m


def mode_test(kind, series):
    a = next(iter(series.values()))
    R.BREADTH_MAX = 101.0; E.BREADTH_MAX = 101.0           # synthetic breadth is ~50% -> don't let it block rule A
    R.B_PRIOR7D_MAX = R.B_VOL24M_MAX = 1e12                # synthetic volumes are above rule B's liquidity cap
    btc_fn = btc_fn_factory(kind)
    start = a.t0 + 16 * 288 * C
    end = a.t0 + (a.n - 2) * C
    cutoff = end - 864 * C
    h_state, h_trades, _ = run_hourly(series, btc_fn, start, cutoff + 864 * C + 7_200_000, 3_600_000)
    mine = sorted((t['sym'], t['entry_ts'], t['exit_ts'], round(t['pnl'], 9)) for t in h_trades if t['entry_ts'] + C <= cutoff)
    ref = sorted(reference(series, btc_fn, start, cutoff))
    assert len(ref) > 10, f'too few reference trades ({len(ref)})'
    assert len(mine) == len(ref), (len(mine), len(ref), len(set(mine) ^ set(ref)))
    for x, y in zip(mine, ref):
        assert x[:3] == y[:3] and abs(x[3] - y[3]) < 1e-6, (x, y)
    print(f'3 engine == reference sim ({kind} regime): OK, {len(ref)} trades, rules {h_state["stats"]["by_rule"]}')
    return h_state, h_trades, btc_fn, start, cutoff + 864 * C + 7_200_000


def test_backfill(series, btc_fn, start, end, h_state, h_trades):
    E.MAX_BACKFILL_H = 10 ** 6                      # lift the 96h safety cap for this test
    m = Mock(series, btc_fn)
    state = st.new_state(cfg.CAPITAL0)
    state['next_t'] = start; state['last_daily_day'] = start // DAYMS
    # bot "alive" at the start, then silent for days, then one run catches up
    now1 = start + 5 * 60_000
    m.now = now1; o1 = engine.run(state, m, now1)
    m.now = end + 5 * 60_000
    o2 = engine.run(state, m, m.now)
    b = sorted((t['sym'], t['entry_ts'], t['exit_ts'], round(t['pnl'], 9)) for t in o1['trades'] + o2['trades'])
    a_ = sorted((t['sym'], t['entry_ts'], t['exit_ts'], round(t['pnl'], 9)) for t in h_trades)
    assert a_ == b, (len(a_), len(b), len(set(a_) ^ set(b)))
    assert abs(state['balance'] - h_state['balance']) < 1e-6, (state['balance'], h_state['balance'])
    assert sorted(p['id'] for p in state['open']) == sorted(p['id'] for p in h_state['open'])
    print(f'4 backfill after a long gap == hourly runs: OK ({len(a_)} trades, balance {state["balance"]:.2f})')


def test_misc(h_state, h_trades):
    f = h_state['stats']['fill']
    assert f['entry']['n'] > 0 and f['exit']['n'] > 0
    slip = f['entry']['slip'] / f['entry']['n']
    assert 0.04 < slip < 0.10, slip                   # mock book: half-spread 0.05% + tiny depth impact
    msgs = h_state['outbox']
    titles = [m['title'] for m in msgs]
    assert any(t.startswith('SHORT') for t in titles) and any(t.startswith('CLOSED') for t in titles)
    assert any(t.startswith('Open trades') for t in titles) and any(t.startswith('Daily PnL') for t in titles)
    for m in msgs:
        m['title'].encode('ascii')                    # header-safe
    for t in h_trades:
        assert -t['margin'] - 1e-9 <= t['pnl'] and t['real_pnl'] is not None
    print('5 fill measure + alerts: OK. sample alerts:')
    shown = set()
    for m in msgs:
        k = m['title'].split()[0]
        if k not in shown:
            shown.add(k)
            print('   ---', m['title']); print('   ' + m['body'].replace('\n', '\n   '))


def test_liquidation_and_timer():
    """Hand-made path: short at 10 (3x): a spike to +33.5% liquidates; otherwise the timer pays notional*(−ret−cost)."""
    n = 1200
    t0 = 1_760_000_000_000 // C * C
    mk = lambda hi_at: scanner.make_series([(t0 + i * C, 1.0, 1.0 + (0.4 if i == hi_at else 0.01), 0.99, 1.0, 1e5) for i in range(n)])
    pos = {'entry_ts': t0 + 10 * C, 'entry_price': 1.0, 'hold': 288, 'margin': 5.0, 'notional': 15.0}
    r = engine.resolve(pos, mk(100), t0 + (n - 1) * C)
    assert r[0] == 'liq' and r[1] == t0 + 101 * C
    r = engine.resolve(pos, mk(900), t0 + (n - 1) * C)
    assert r[0] == 'timer' and r[1] == t0 + (10 + 288) * C
    assert engine.resolve(pos, mk(900), t0 + 100 * C) is None       # timer not elapsed yet
    print('6 liquidation / timer resolution: OK')


if __name__ == '__main__':
    test_liquidation_and_timer()
    if not HAVE_BT:
        sys.exit(0)
    series = build()
    test_scanner(series)
    test_regime(series)
    for kind in ('down', 'up'):
        hs, ht, bf_, start, end = mode_test(kind, series)
        if kind == 'down':
            test_backfill(series, bf_, start, end, hs, ht)
            test_misc(hs, ht)
    print('ALL TESTS PASSED')
