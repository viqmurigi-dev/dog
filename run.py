"""Entry point for GitHub Actions (and local use): python run.py"""
import os, sys, time
from trader import state as st, engine, notify
from trader.binance import Binance
from trader.config import CAPITAL0

STATE = os.environ.get('STATE_FILE', 'state/state.json')
TRADES = os.environ.get('TRADES_FILE', 'state/trades.csv')


def main():
    state, _ = st.load(STATE, CAPITAL0)
    now_ms = int(os.environ.get('NOW_MS', time.time() * 1000))
    out = engine.run(state, Binance(), now_ms)
    st.append_trades(out['trades'], TRADES)
    st.save(state, STATE)                      # persist trades/balance BEFORE sending alerts
    notify.flush(state)
    st.save(state, STATE)
    print(f"run ok: balance {state['balance']:.2f}, open {len(state['open'])}, closed this run {len(out['trades'])}")


if __name__ == '__main__':
    main()
