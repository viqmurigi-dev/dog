"""Daily regime from COMPLETED days only (day D uses closes up to D-1) + the A/B rule decision."""
from .config import *


def compute(day, btc, alts):
    """btc: {day: close}; alts: {sym: {day: (close, quote_vol)}}. Returns {'btc_vs50','breadth20','tot'} (keys may be None)."""
    m = {'btc_vs50': None, 'breadth20': None, 'tot': 0}
    c1 = btc.get(day - 1)
    if c1:
        vals = [btc[day - k] for k in range(1, 51) if (day - k) in btc]
        if len(vals) >= 45:
            m['btc_vs50'] = c1 / (sum(vals) / len(vals)) - 1
    above = tot = 0
    for d in alts.values():
        x = d.get(day - 1)
        if not x or x[1] < 1_000_000:
            continue
        w = [d[day - k][0] for k in range(1, 21) if (day - k) in d]
        if len(w) < 18:
            continue
        tot += 1
        above += x[0] > sum(w) / len(w)
    m['tot'] = tot
    if tot >= 30:
        m['breadth20'] = 100.0 * above / tot
    return m


def rule_for(sig, reg):
    """-> 'A' / 'B' / None (same order and filters as select() in backtest_leverage.py)."""
    b50, br = reg.get('btc_vs50'), reg.get('breadth20')
    if b50 is None:
        return None
    if b50 < 0 and br is not None and br < BREADTH_MAX:
        return 'A'
    if b50 >= BULL_THR and sig['prior7d'] <= B_PRIOR7D_MAX and sig['vol24_m'] <= B_VOL24M_MAX:
        return 'B'
    return None
