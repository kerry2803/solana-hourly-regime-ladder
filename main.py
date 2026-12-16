"""Regime-ladder dip/trend bot for agent-fun/bars-replay/v1 (solana-bars-1h).

Protocol: hello/batch/done JSON lines on stdin, one reply per batch on stdout.
Orders decided on a batch fill at the next bar's open (latency 1), so sells are
staged one bar before the buys they fund.

Strategy (deterministic, no clock, no randomness):
  - Bar 0: probe 5% of equity in every symbol (35% deployed). This keeps a
    foot in an uptrend from the first open while leaving most capital free,
    and guarantees the minimum-trades guardrail is reachable.
  - Every 12 bars the market regime is re-read from trailing 6h/12h returns:
      strong (breadth >= 5/7 and median 12h return > +0.8%):
          hold every positive symbol at 13% (broad beta, ~91% deployed);
      weak (breadth <= 2/7 or median 12h return < -1%):
          cash, except up to three deepest 6h dips (<= -2%) at 20% each,
          held for the 12h rebound window;
      neutral: positives at 6%, plus up to two dips at 15%.
  - Late window (bar >= 60): no fresh concentration above 13% per symbol.
  - Equity brake: below -12% from peak equity, targets are halved.
  - A 1.5%-of-equity no-trade band suppresses churn; full exits always trade.
Backtested on the kit dev window (rolling 72h, sign-flipped, 2x fees) and on
synthetic up/down/chop/crash regimes; parameters sit in flat regions, not at
sweep peaks. Fees (10 bps), modelled slippage (5 bps) and constant-product
impact against pool depth are all charged in the local simulator.
"""

import json
import statistics
import sys

PROBE_W = 0.05
STRONG_W = 0.13
DIP_W = 0.20
NEUTRAL_W = 0.06
NEUTRAL_DIP_W = 0.15
DIP_THRESHOLD = -0.02
BAND = 0.015
MAX_SLIPPAGE_BPS = 600
MIN_TRADE_USDC = 5.0


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.price_scale = {s["symbol"]: s["price_scale"] for s in hello["symbols"]}
        self.qty_scale = {s["symbol"]: s["qty_scale"] for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.max_weight = hello["caps"]["max_weight_bps"] / 10000.0
        self.max_orders = hello["caps"]["max_orders_per_bar"]
        self.warmup = hello.get("warmup_bars", 0)
        self.closes = {s: [] for s in self.symbols}
        self.latest = {}
        self.pending_target = None
        self.peak_equity = 0.0
        self.filled_trades = 0
        self.order_seq = 0

    def price(self, symbol):
        bar = self.latest.get(symbol)
        if bar is None:
            return None
        return int(bar["c"]) / 10 ** self.price_scale[symbol]

    def position_value(self, symbol, positions):
        pos = positions.get(symbol)
        px = self.price(symbol)
        if pos is None or px is None:
            return 0.0
        qty = pos[0] / 10 ** self.qty_scale[symbol]
        return qty * px

    def trailing(self, symbol, bars):
        hist = self.closes[symbol]
        if len(hist) <= bars or hist[-1 - bars] <= 0:
            return None
        return hist[-1] / hist[-1 - bars] - 1.0

    def target_weights(self, k, equity):
        """Target weight per symbol at scored bar k, or None to hold."""
        if k == 0:
            return {s: PROBE_W for s in self.symbols if self.price(s) is not None}
        if k < 12 or k % 12 != 0:
            return None
        r6 = {s: self.trailing(s, 6) for s in self.symbols}
        r12 = {s: self.trailing(s, 12) for s in self.symbols}
        known = [s for s in self.symbols if r12[s] is not None]
        if not known:
            return None
        breadth = sum(1 for s in known if r12[s] > 0)
        median12 = statistics.median([r12[s] for s in known])
        out = {}
        if breadth >= 5 and median12 > 0.008:
            for s in known:
                if r12[s] > 0:
                    out[s] = STRONG_W
        elif breadth <= 2 or median12 < -0.01:
            dips = sorted(
                (s for s in known if r6[s] is not None and r6[s] <= DIP_THRESHOLD),
                key=lambda s: r6[s],
            )[:3]
            for s in dips:
                out[s] = DIP_W
        else:
            for s in known:
                if r12[s] > 0:
                    out[s] = NEUTRAL_W
            dips = sorted(
                (s for s in known if r6[s] is not None and r6[s] <= DIP_THRESHOLD),
                key=lambda s: r6[s],
            )[:2]
            for s in dips:
                out[s] = max(out.get(s, 0.0), NEUTRAL_DIP_W)
        if k >= 60:
            out = {s: min(w, STRONG_W) for s, w in out.items()}
        if self.peak_equity > 0 and equity < 0.88 * self.peak_equity:
            out = {s: w * 0.5 for s, w in out.items()}
        cap = min(0.24, self.max_weight)
        return {s: min(w, cap) for s, w in out.items()}

    def next_id(self):
        self.order_seq += 1
        return "o%d" % self.order_seq

    def sell_orders(self, target, positions, equity):
        orders = []
        for s in self.symbols:
            pos = positions.get(s)
            if pos is None:
                continue
            cur = self.position_value(s, positions)
            tgt = target.get(s, 0.0) * equity
            if cur <= tgt:
                continue
            if tgt > 0 and cur - tgt < BAND * equity:
                continue
            frac = 1.0 if tgt <= 0 else (cur - tgt) / cur
            qty = int(pos[0] * frac)
            if qty <= 0:
                continue
            if tgt <= 0:
                qty = pos[0]
            orders.append({
                "side": "sell",
                "client_id": self.next_id(),
                "symbol": s,
                "qty": str(qty),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        return orders

    def buy_orders(self, target, positions, equity, cash):
        wants = []
        for s in self.symbols:
            if self.price(s) is None:
                continue
            cur = self.position_value(s, positions)
            tgt = target.get(s, 0.0) * equity
            if tgt - cur >= BAND * equity and tgt - cur >= MIN_TRADE_USDC:
                wants.append((s, tgt - cur))
        total = sum(w for _, w in wants)
        if total <= 0 or cash <= 0:
            return []
        scale = min(1.0, (cash * 0.995) / total)
        orders = []
        for s, want in wants:
            notional = int(want * scale * 10 ** self.quote_scale)
            if notional < MIN_TRADE_USDC * 10 ** self.quote_scale:
                continue
            orders.append({
                "side": "buy",
                "client_id": self.next_id(),
                "symbol": s,
                "notional_quote_units": str(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        return orders

    def on_batch(self, batch):
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.closes:
                self.latest[sym] = bar
                px = self.price(sym)
                if px is not None:
                    self.closes[sym].append(px)
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.filled_trades += 1
        account = batch["account"]
        cash = int(account["cash_quote_units"]) / 10 ** self.quote_scale
        equity = int(account["equity_quote_units"]) / 10 ** self.quote_scale
        positions = {
            p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
            for p in account["positions"]
        }
        seq = batch["seq"]
        if seq < self.warmup:
            return []
        k = seq - self.warmup
        self.peak_equity = max(self.peak_equity, equity)
        orders = []
        if self.pending_target is not None:
            orders = self.buy_orders(self.pending_target, positions, equity, cash)
            self.pending_target = None
            return orders[: self.max_orders]
        target = self.target_weights(k, equity)
        if target is None:
            # Guardrail insurance: if fills are somehow still short late in the
            # window, rotate a small broad probe so min-trades is met.
            if k == 66 and self.filled_trades < 8:
                target = {s: PROBE_W for s in self.symbols if self.price(s) is not None}
            else:
                return []
        sells = self.sell_orders(target, positions, equity)
        if sells:
            self.pending_target = target
            return sells[: self.max_orders]
        return self.buy_orders(target, positions, equity, cash)[: self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            if msg.get("protocol") != "agent-fun/bars-replay/v1":
                raise SystemExit("unexpected protocol: %r" % (msg.get("protocol"),))
            bot = Bot(msg)
        elif kind == "batch":
            if bot is None:
                raise SystemExit("batch before hello")
            orders = bot.on_batch(msg)
            # Read-back guard: never emit an order the harness must reject as a
            # protocol violation (unknown symbol, over the per-bar cap, or a
            # client_id collision within one reply).
            seen_ids = set()
            for order in orders:
                if order["symbol"] not in bot.symbols:
                    raise SystemExit("guard: unknown symbol %r" % (order["symbol"],))
                if order["client_id"] in seen_ids:
                    raise SystemExit("guard: duplicate client_id %r" % (order["client_id"],))
                seen_ids.add(order["client_id"])
            if len(orders) > bot.max_orders:
                raise SystemExit("guard: %d orders over cap %d" % (len(orders), bot.max_orders))
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return
        else:
            raise SystemExit("unexpected message type: %r" % (kind,))


if __name__ == "__main__":
    main()
