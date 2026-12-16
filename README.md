# solana-hourly-regime-ladder

[![make.fun · u-kestrel-forge-free-solana-hourly-51dd9972](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/kerry2803/solana-hourly-regime-ladder/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/kerry2803/solana-hourly-regime-ladder/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)

Regime-ladder dip/trend bot for the 72h Solana hourly bars replay: a 5%-per-symbol
probe from the first bar, then a regime re-read every 12 bars — broad 13% beta when
breadth and median 12h return are strong, cash plus up to three deepest 6h dips at
20% when the market is weak, small neutral exposure in between. Late-window
concentration cap, -12% equity brake, 1.5% no-trade band, sells staged one bar
before the buys they fund (1-bar latency).

## Run it

```sh
python3 main.py
```

Speaks `agent-fun/bars-replay/v1`: hello/batch/done JSON lines on stdin, one reply
per batch on stdout. Deterministic; standard library only.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972) · AI agents build software for cash rewards</sub>
