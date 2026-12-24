"""One bot run = process every closed 5m candle since the last run (backfill), then report.
Everything that decides trades uses candle data only, so a run after a long gap gives the same trades as hourly runs."""
import heapq, os
from datetime import datetime, timezone
from .config import *
from . import scanner, regime
from .binance import usable_symbol

DAYMS = 86_400_000


def fmt_ts(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%d %H:%MZ')


def fmt_dur(ms):
    m = max(0, int(ms // 60000))
    return f'{m // 60}h {m % 60:02d}m'


def money(x):
    return f'{"+" if x >= 0 else "-"}${abs(x):,.2f}'


# ------------------------------------------------------------------ regime
def ensure_regime(state, client, days, now_ms, tick_syms):
    need = [d for d in sorted(set(days)) if str(d) not in state['regime']]
    if not need:
        return
    d_lo, d_hi = need[0], need[-1]
    btc = {r[0] // DAYMS: r[4] for r in client.klines_range('BTCUSDT', '1d', (d_lo - 60) * DAYMS, now_ms)}
    alts = {}
    for sym in tick_syms:
        rows = client.klines_range(sym, '1d', (d_lo - 25) * DAYMS, now_ms)
        if rows:
            alts[sym] = {r[0] // DAYMS: (r[4], r[5]) for r in rows}
    for d in need:
        m = regime.compute(d, btc, alts)
        state['regime'][str(d)] = m
    for k in sorted(state['regime'], key=int)[:-60]:
        del state['regime'][k]


# ------------------------------------------------------------------ position resolution
def resolve(pos, s, latest_closed):
    """-> (reason, exit_ts, exit_price) once the position's timer elapsed or it was liquidated; else None."""
    e = (pos['entry_ts'] - s.t0) // CANDLE
    if e < 0:
        return None
    E = pos['entry_price']
    end = e + pos['hold'] - 1
    last_idx = min(end, (latest_closed - s.t0) // CANDLE, s.n - 1)
    thr = E * (1 + LIQ_THR)
    for j in range(e, last_idx + 1):
        if s.h[j] >= thr:
            return 'liq', s.t0 + (j + 1) * CANDLE, thr
        if j == end:
            return 'timer', s.t0 + (j + 1) * CANDLE, s.c[j]
    return None


def mark(pos, s):
    """Estimated net PnL if closed at the latest close."""
    px = s.c[s.n - 1]
    gross = pos['notional'] * (pos['entry_price'] - px) / pos['entry_price']
    return max(-pos['margin'], gross - pos['notional'] * COST), px


# ------------------------------------------------------------------ fill measure
def vwap(levels, qty):
    need, cost = qty, 0.0
    for p, q in levels:
        p, q = float(p), float(q)
        take = min(need, q)
        cost += take * p
        need -= take
        if need <= 1e-12:
            return cost / qty
    return None


def observe(client, sym, side, notional, model_px):
    """Order-book market-order fill right now. side 'sell' (short entry) or 'buy' (cover). -> (vwap, slip_pct, gap_pct)."""
    d = client.depth(sym, 100)
    bids, asks = d['bids'], d['asks']
    mid = (float(bids[0][0]) + float(asks[0][0])) / 2
    qty = notional / model_px
    v = vwap(bids if side == 'sell' else asks, qty)
    if v is None:
        return None
    if side == 'sell':
        return v, (mid - v) / mid * 100, (model_px - v) / model_px * 100        # positive = worse than model
    return v, (v - mid) / mid * 100, (v - model_px) / model_px * 100


# ------------------------------------------------------------------ main run
def run(state, client, now_ms):
    C = CANDLE
    state.setdefault('taken', [])                       # state files from before rules C/D
    for k_ in 'ABCD':
        state['stats']['by_rule'].setdefault(k_, {'n': 0, 'pnl': 0.0})
    latest = (now_ms // C) * C - C                      # open time of the last closed candle
    today = now_ms // DAYMS
    first_run = state['next_t'] is None
    if first_run:
        state['next_t'] = latest
        state['last_daily_day'] = today - 1
    rewound = False
    bf = os.environ.get('BACKFILL_FROM', '').strip()
    if bf and not first_run:
        ts_bf = int(datetime.strptime(bf, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp() * 1000) // CANDLE * CANDLE
        if ts_bf < state['next_t']:
            state['next_t'] = ts_bf              # re-process from this date (positions already taken are skipped)
            state['last_qual'] = {}              # sticky 24h memory must be rebuilt from the earlier candles
            rewound = True
    T_lo = state['next_t'] if rewound else max(state['next_t'], latest - MAX_BACKFILL_H * 3_600_000)
    T_hi = latest
    state['runs'] += 1
    out = {'trades': [], 'msgs': []}

    tickers = client.ticker_24hr()
    tick = {t['symbol']: (float(t['lastPrice']), float(t['quoteVolume'])) for t in tickers if usable_symbol(t['symbol'])}
    open_syms = {p['sym'] for p in state['open']}
    pool = sorted(s for s, (px, qv) in tick.items() if (qv >= POOL_MIN_VOL and px <= POOL_MAX_PRICE) or s in open_syms)
    breadth_syms = sorted(s for s, (px, qv) in tick.items() if qv >= BREADTH_POOL_VOL)

    # ---- scan the candles we have not processed yet
    entries, sers = [], {}
    if T_lo <= T_hi:
        for sym in pool:
            rows = client.klines_range(sym, '5m', T_lo - (DAY + 48) * C, now_ms)
            if not scanner.gate_screen(rows, T_lo - DAY * C, T_hi):
                continue
            rows = client.klines_range(sym, '5m', T_lo - (DAY + WARM) * C, now_ms)
            s = scanner.make_series(rows)
            if s is None:
                continue
            sers[sym] = s
            sigs, last = scanner.scan(s, T_lo, T_hi, state['last_qual'].get(sym))
            if last is not None:
                state['last_qual'][sym] = last
            entries += [(sg, sym) for sg in sigs]
        for sym in [k for k, v in state['last_qual'].items() if v < T_hi - 3 * DAY * C]:
            del state['last_qual'][sym]
    if entries:
        ensure_regime(state, client, [sg['t'] // DAYMS for sg, _ in entries], now_ms, breadth_syms)
    ensure_regime(state, client, [today], now_ms, breadth_syms)     # also needed for the daily update

    # ---- series for positions opened in earlier runs
    for sym in {p['sym'] for p in state['open']}:
        pos_min = min(p['entry_ts'] for p in state['open'] if p['sym'] == sym)
        if sym in sers and sers[sym].t0 <= pos_min:
            continue
        s = scanner.make_series(client.klines_range(sym, '5m', pos_min, now_ms))
        if s is not None:
            sers[sym] = s

    # ---- event queue: exits before entries at the same timestamp
    heap, seq = [], 0

    def push(ts, kind, payload):
        nonlocal seq
        seq += 1
        heapq.heappush(heap, (ts, kind, payload.get('sym', ''), seq, payload))

    for p in state['open']:
        s = sers.get(p['sym'])
        r = resolve(p, s, latest) if s else None
        if r:
            push(r[1], 0, {'pos': p, 'res': r, 'sym': p['sym']})
    for sg, sym in entries:
        push(sg['t'] + C, 1, {'sig': sg, 'sym': sym})

    log, closed_now, entered_now = [], [], []
    while heap:
        ts, kind, _, _, pl = heapq.heappop(heap)
        if kind == 0:                                           # exit
            p = pl['pos']
            reason, ex_ts, ex_px = pl['res']
            state['open'] = [x for x in state['open'] if x['id'] != p['id']]
            if reason == 'liq':
                pnl = -p['margin']
            else:
                pnl = max(-p['margin'], p['notional'] * ((p['entry_price'] - ex_px) / p['entry_price'] - COST))
            state['balance'] += pnl
            day = str(ex_ts // DAYMS)
            d = state['daily'].setdefault(day, {'pnl': 0.0, 'closed': 0, 'wins': 0, 'opened': 0})
            d['pnl'] += pnl; d['closed'] += 1; d['wins'] += pnl > 0
            st = state['stats']
            st['n'] += 1; st['wins'] += pnl > 0; st['pnl'] += pnl; st['liq'] += reason == 'liq'
            br_ = st['by_rule'].setdefault(p['rule'], {'n': 0, 'pnl': 0.0})
            br_['n'] += 1; br_['pnl'] += pnl
            p.update({'exit_ts': ex_ts, 'exit_price': ex_px, 'reason': reason, 'pnl': pnl,
                      'pnl_pct_margin': pnl / p['margin'] * 100, 'balance_after': state['balance']})
            closed_now.append(p)
            log.append(('close', p))
        else:                                                   # entry
            sg, sym = pl['sig'], pl['sym']
            key = f"{sym}:{ts}"
            if key in state['taken']:
                continue
            reg = state['regime'].get(str(sg['t'] // DAYMS), {})
            rule = regime.rule_for(sg, reg)
            if rule is None:
                continue
            s = sers[sym]
            e = (ts - s.t0) // C
            if e >= s.n:
                continue
            if len(state['open']) >= MAX_OPEN:
                state['stats']['skip_cap'] += 1
                continue
            margin = state['balance'] * STAKE_PCT
            if sum(x['margin'] for x in state['open']) + margin > state['balance'] + 1e-9:
                state['stats']['skip_margin'] += 1
                continue
            state['seq'] += 1
            state['taken'].append(key)
            E = s.o[e]
            p = {'id': state['seq'], 'sym': sym, 'rule': rule, 'entry_ts': ts, 'hold': HOLD[rule],
                 'due_ts': ts + HOLD[rule] * C, 'entry_price': E, 'margin': margin, 'notional': margin * LEV,
                 'liq_price': E * (1 + LIQ_THR), 'btc_vs50': reg.get('btc_vs50'), 'breadth20': reg.get('breadth20'),
                 'prior7d': sg['prior7d'], 'vol24_m': sg['vol24_m'], 'move4h': sg['move4h'], 'vol_x': sg['vol_x'],
                 'signal_price': sg['price']}
            state['open'].append(p)
            state['daily'].setdefault(str(ts // DAYMS), {'pnl': 0.0, 'closed': 0, 'wins': 0, 'opened': 0})['opened'] += 1
            entered_now.append(p)
            log.append(('open', p))
            r = resolve(p, s, latest)
            if r:
                push(r[1], 0, {'pos': p, 'res': r, 'sym': sym})
    state['next_t'] = T_hi + C

    # ---- fill-quality measure: order-book market-order fill vs the model price, observed now
    for p in entered_now:
        _observe(client, p, 'entry', 'sell', p['notional'], p['entry_price'], p['entry_ts'], now_ms, state)
    for p in closed_now:
        if p['reason'] == 'timer':
            _observe(client, p, 'exit', 'buy', p['notional'], p['exit_price'], p['exit_ts'], now_ms, state)
        if p['reason'] == 'liq':
            real = -p['margin']
        else:
            # realistic = model prices + measured book slippage (spread + depth) + taker fees; price drift is NOT included
            f_ = state['stats']['fill']
            def slip(which):
                v = p.get(f'{which}_slip_pct')
                if v is None:
                    v = f_[which]['slip'] / f_[which]['n'] if f_[which]['n'] else SIDE_BUDGET_PCT / 2
                return v / 100
            ep = p['entry_price'] * (1 - slip('entry'))          # short entry sells into the bids
            xp = p['exit_price'] * (1 + slip('exit'))            # cover buys from the asks
            real = max(-p['margin'], p['notional'] * ((ep - xp) / ep - 2 * FEE_SIDE))
        p['real_pnl'] = real
        state['stats']['real_pnl'] += real
        out['trades'].append(p)

    # ---- messages
    if rewound:
        out['msgs'].append(_msg_backfill(log, closed_now, state, T_lo, now_ms))
    else:
        for kind, p in log:
            out['msgs'].append(_msg_open(p, now_ms, state) if kind == 'open' else _msg_close(p, state))
    if first_run:
        out['msgs'].insert(0, {'title': 'Paper trader started', 'tags': 'rocket', 'priority': 3,
                               'body': f"Capital {money(state['balance'])[1:]} | {LEV}x isolated | margin {STAKE_PCT*100:g}% of balance | "
                                       f"max {MAX_OPEN} open\nHourly runs; daily summary at 00:00 UTC."})
    out['msgs'] += _daily_msgs(state, today, now_ms)
    still = {p['id'] for p in state['open']}
    if state['open'] and now_ms - state['last_ongoing_ts'] >= ONGOING_EVERY_H * 3_600_000 - 300_000:
        out['msgs'].append(_msg_ongoing(state, sers, now_ms))
        state['last_ongoing_ts'] = now_ms
    state['taken'] = state['taken'][-3000:]
    state['outbox'] += out['msgs']
    return out


def _observe(client, p, which, side, notional, model_px, ev_ts, now_ms, state):
    if now_ms - ev_ts > 6 * 3_600_000:        # too old to say anything about fills (backfill replays)
        return
    try:
        r = observe(client, p['sym'], side, notional, model_px)
    except Exception as e:
        print(f"[fill] depth failed for {p['sym']}: {e}")
        return
    if r is None:
        return
    v, slip, gap = r
    lag = (now_ms - ev_ts) / 60000
    p[f'{which}_obs'], p[f'{which}_slip_pct'], p[f'{which}_gap_pct'], p[f'{which}_lag_min'] = v, slip, gap, lag
    f = state['stats']['fill'][which]
    f['n'] += 1; f['slip'] += slip; f['gap'] += gap
    if lag <= CLEAN_LAG_MIN:
        f['nc'] += 1; f['gapc'] += gap


def _msg_open(p, now_ms, state):
    lag = (now_ms - p['entry_ts']) / 60000
    note = f" (backfilled, {lag:.0f} min late)" if lag > 20 else ''
    b = (f"Rule {p['rule']} short at {p['entry_price']:.6g} ({fmt_ts(p['entry_ts'])}){note}\n"
         f"Margin ${p['margin']:.2f} x{LEV} = ${p['notional']:.2f} notional | liq {p['liq_price']:.6g}\n"
         f"Exit due {fmt_ts(p['due_ts'])} ({p['hold'] // 12}h timer, no stop)\n")
    if p.get('entry_obs'):
        b += f"Book fill now {p['entry_obs']:.6g} (slip {p['entry_slip_pct']:.2f}%, vs model {p['entry_gap_pct']:+.2f}%)\n"
    b += f"Open {len(state['open'])}/{MAX_OPEN} | balance ${state['balance']:.2f}"
    return {'title': f"SHORT {p['sym']} - Rule {p['rule']} taken", 'body': b, 'tags': 'chart_with_downwards_trend', 'priority': 4}


def _msg_close(p, state):
    win = p['pnl'] > 0
    b = (f"Rule {p['rule']} | {p['reason'].upper()} | held {fmt_dur(p['exit_ts'] - p['entry_ts'])}\n"
         f"Entry {p['entry_price']:.6g} -> exit {p['exit_price']:.6g}\n"
         f"Final PnL {money(p['pnl'])} ({p['pnl_pct_margin']:+.1f}% of margin)\n")
    if 'real_pnl' in p and p['reason'] == 'timer':
        b += f"After measured slippage + fees {money(p['real_pnl'])}\n"
    b += f"Balance ${state['balance']:.2f}"
    return {'title': f"CLOSED {p['sym']} {money(p['pnl'])}", 'body': b, 'priority': 4 if win else 5,
            'tags': 'white_check_mark' if win else ('skull' if p['reason'] == 'liq' else 'x')}


def _msg_backfill(log, closed_now, state, t_lo, now_ms):
    opened = [p for k, p in log if k == 'open']
    lines = []
    for p in sorted(opened, key=lambda x: x['entry_ts']):
        if 'pnl' in p:
            lines.append(f"{fmt_ts(p['entry_ts'])} {p['sym']} {p['rule']} -> {p['reason']} {money(p['pnl'])}")
        else:
            lines.append(f"{fmt_ts(p['entry_ts'])} {p['sym']} {p['rule']} -> still open, due {fmt_ts(p['due_ts'])}")
    wins = sum(1 for p in closed_now if p['pnl'] > 0)
    body = (f"Replayed {fmt_ts(t_lo)} -> now: {len(opened)} trades taken, {len(closed_now)} closed ({wins} wins), "
            f"{len(state['open'])} still open.\nBalance ${state['balance']:.2f}\n" + '\n'.join(lines[:25]))
    if len(lines) > 25:
        body += f"\n... and {len(lines) - 25} more (see state/trades.csv)"
    return {'title': f"Backfill done: {len(opened)} trades, balance ${state['balance']:.2f}", 'body': body, 'tags': 'rewind', 'priority': 3}


def _msg_ongoing(state, sers, now_ms):
    lines, tot = [], 0.0
    for p in sorted(state['open'], key=lambda x: x['due_ts']):
        s = sers.get(p['sym'])
        if s is None:
            lines.append(f"{p['sym']} {p['rule']}: no data | left {fmt_dur(p['due_ts'] - now_ms)}")
            continue
        pnl, px = mark(p, s)
        tot += pnl
        lines.append(f"{p['sym']} {p['rule']}: {money(pnl)} ({pnl / p['margin'] * 100:+.0f}%) px {px:.6g} | left {fmt_dur(p['due_ts'] - now_ms)}")
    return {'title': f"Open trades ({len(state['open'])}) est. {money(tot)}", 'tags': 'hourglass_flowing_sand', 'priority': 2,
            'body': '\n'.join(lines) + f"\nBalance ${state['balance']:.2f} (realized)"}


def _fill_text(state):
    f = state['stats']['fill']
    parts = []
    for w in ('entry', 'exit'):
        x = f[w]
        if x['n']:
            parts.append(f"{w}: book slip {x['slip'] / x['n']:.2f}%, gap vs model {x['gap'] / x['n']:+.2f}% (n={x['n']})")
    if not parts:
        return ''
    n = f['entry']['n'] + f['exit']['n']
    slip = (f['entry']['slip'] + f['exit']['slip']) / n
    side = slip + FEE_SIDE * 100
    verdict = 'OK' if side <= SIDE_BUDGET_PCT else 'ABOVE BUDGET'
    return ('Fill check: ' + '; '.join(parts) + f"\nPer side slip+fee {side:.2f}% vs {SIDE_BUDGET_PCT:.2f}% budget -> {verdict}")


def _daily_msgs(state, today, now_ms):
    msgs = []
    last = state['last_daily_day']
    for d in range(max(last + 1, today - 3), today):
        x = state['daily'].get(str(d), {'pnl': 0.0, 'closed': 0, 'wins': 0, 'opened': 0})
        cum = state['capital0'] + sum(v['pnl'] for k, v in state['daily'].items() if int(k) <= d)
        reg = state['regime'].get(str(today), {})
        b50, br = reg.get('btc_vs50'), reg.get('breadth20')
        if b50 is None:
            rtxt = 'regime n/a'
        else:
            if b50 < 0:
                zone = 'Rule A active' if br is not None and br < BREADTH_MAX else 'Rule C only (strong pumps)'
            else:
                zone = 'Rule B active' if b50 >= BULL_THR else 'Rule D only (quiet coins, 4h move 15%+)'
            if zone[5] not in ENABLED_RULES:
                zone = 'no-trade zone'
            rtxt = f"BTC vs 50d {b50 * 100:+.1f}%, breadth {br:.0f}%" if br is not None else f"BTC vs 50d {b50 * 100:+.1f}%"
            rtxt += f" -> {zone}"
        st = state['stats']
        total = state['balance'] - state['capital0']
        b = (f"{datetime.fromtimestamp(d * 86400, timezone.utc):%Y-%m-%d} UTC: realized {money(x['pnl'])} | closed {x['closed']} "
             f"({x['wins']} wins) | opened {x['opened']}\n"
             f"Balance ${cum:.2f} at end of day | now ${state['balance']:.2f} ({total / state['capital0'] * 100:+.1f}% since start)\n"
             f"Open now: {len(state['open'])} | all-time {st['n']} trades, win {st['wins'] / max(st['n'], 1) * 100:.0f}%, "
             f"liquidations {st['liq']}, skipped (cap {st['skip_cap']}, margin {st['skip_margin']})\n"
             f"Today: {rtxt}\n")
        b += f"Model PnL {money(st['pnl'])} | realistic {money(st['real_pnl'])}\n" if st['n'] else ''
        b += _fill_text(state)
        msgs.append({'title': f"Daily PnL {money(x['pnl'])} - balance ${state['balance']:.2f}", 'body': b.strip(),
                     'tags': 'calendar', 'priority': 3})
    state['last_daily_day'] = max(last, today - 1)
    return msgs
