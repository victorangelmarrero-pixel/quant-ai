# Stress tests and limits of the three strategies

All results are simulated, after costs, with $1,500 per trade. The linked study write-ups are in Spanish.

## 200-day trend

[Rules](crypto_trend_week_preregistration.md) · [Test with more coins](../research/strongest-coins/resultado.md)

- **Selection:** the 7 coins and the rule were chosen on the same years that are reported (July 2015 to June 2024), so the profit is optimistic. It has not been run on later data. The live test is its first unseen data.
- **Luck check:** in 7% of the shuffled markets, the best rule scored as well as this one.
- **More coins:** adding the 15 most traded coins lowered the profit from $22,295 to $13,756, and adding 30 lowered it to $10,022. The added coins lost money: $8,586 and $10,174.
- **Fees:** the main result assumes 0.24% per round trip. At 1.55% the profit falls to $3,694. At 2.20%, Robinhood's estimated cost, it becomes a $5,536 loss.

## Calm and breakout

[Rules](../research/crypto-lab/preregistro.md) · [Results](../research/crypto-lab/resultado.md)

- **Later data:** the rule was fixed before a single run on July 2024 to November 2026. It made $2,652 in 236 trades, with a profit factor of 1.47 and a maximum drawdown of $1,940. Other rules had already used those years, so they were not completely fresh.
- **Concentration:** without the 5 best trades, that later result is $0. The 95% interval runs from -$1,990 to $8,082.
- **Other coins:** on 101 coins not used to choose the rule, it made $3,489 at 0.24% per round trip and lost $3,732 at 1.04%.
- **Fees:** at 1.55% per round trip the later period loses $2,053. At 2.20% it loses $3,710.

| Statistical check | Result | Required | Met |
|---|---|---|---|
| Walk-forward, 2018 to June 2024 | $8,163, against $3,589 for the same money simply invested; 6 of 7 periods | Beat the benchmark | Yes |
| Probability of backtest overfitting | 0.13 | 0.20 or less | Yes |
| 59 shuffled markets | p = 0.017 | Better than chance | Yes |
| Neighbouring settings | 100% profitable | Mostly profitable | Yes |
| Reality Check | p = 0.056 | Below 0.05 | No |
| Deflated Sharpe | Near 0 | 0.95 or more | No |

## Noise zone

[Rules](../research/nasdaq-noise-zone/preregistro.md) · [Results](../research/nasdaq-noise-zone/resultado.md)

- **Not a blind test:** it is based on published research that already covered these years.
- **Against buy and hold:** the strategy made $1,403 with a $164 maximum drawdown. Holding $1,500 of QQQ made $7,935 with a 35.6% drawdown.
- **Concentration:** the 14 best days made $742 of the $1,403.
- **Fees:** at 0.05% per round trip the profit falls to $355.
- **Independent check:** a second program, written separately, reproduced the first version of the rule from 2021 onwards ($880.30). The live test uses the second version, which adds a fixed 1% stop.
