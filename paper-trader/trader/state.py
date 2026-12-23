import csv, json, os, tempfile

TRADE_COLS = ['id', 'sym', 'rule', 'entry_ts', 'exit_ts', 'reason', 'entry_price', 'exit_price', 'margin', 'notional',
              'pnl', 'pnl_pct_margin', 'balance_after', 'real_pnl', 'entry_obs', 'exit_obs', 'entry_lag_min',
              'exit_lag_min', 'entry_slip_pct', 'exit_slip_pct', 'entry_gap_pct', 'exit_gap_pct', 'btc_vs50', 'breadth20',
              'prior7d', 'vol24_m', 'move4h', 'vol_x']


def new_state(capital):
    return {'version': 1, 'capital0': capital, 'balance': capital, 'next_t': None, 'seq': 0, 'open': [],
            'last_qual': {}, 'regime': {}, 'last_daily_day': None, 'last_ongoing_ts': 0, 'daily': {}, 'outbox': [], 'taken': [],
            'stats': {'n': 0, 'wins': 0, 'liq': 0, 'pnl': 0.0, 'real_pnl': 0.0, 'skip_cap': 0, 'skip_margin': 0,
                      'by_rule': {k: {'n': 0, 'pnl': 0.0} for k in 'ABCD'},
                      'fill': {'entry': {'n': 0, 'slip': 0.0, 'gap': 0.0, 'nc': 0, 'gapc': 0.0},
                               'exit': {'n': 0, 'slip': 0.0, 'gap': 0.0, 'nc': 0, 'gapc': 0.0}}},
            'runs': 0}


def load(path, capital):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f), False
    return new_state(capital), True


def save(state, path):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or '.')
    with os.fdopen(fd, 'w') as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def append_trades(rows, path):
    if not rows:
        return
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, TRADE_COLS, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerows(rows)
