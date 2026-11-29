# Alpaca IEX historical data setup

**Requires user approval.** The adapter is disabled by default and the public
acquisition tiers do not include Alpaca.

1. After approving the account and reviewing the market data terms, create a
   free account through the [Alpaca Market Data site](https://alpaca.markets/data).
2. Create market data credentials in the user portal. Set `ALPACA_DATA_KEY_ID`
   and `ALPACA_DATA_SECRET` in the current shell through your secret manager or
   the prompts below. The adapter reads process environment variables.
3. Set `QUANT_AI_ALPACA_DATA_ENABLED=1` for the process and pass
   `--allow-alpaca` explicitly. Use a local watchlist entry for the IEX series.

For zsh, the prompts keep inputs out of shell history and terminal output.

```zsh
read -rs 'ALPACA_DATA_KEY_ID?Market data key ID: '
print
read -rs 'ALPACA_DATA_SECRET?Market data secret: '
print
export ALPACA_DATA_KEY_ID ALPACA_DATA_SECRET
```

For example, save the following as a separate local watchlist such as
`config/iex-watchlist.toml`.

```toml
[[instrument]]
symbol = "SPY"
asset_class = "etf"
provider = "alpaca"
timeframes = ["1d"]
```

After approval, run the data-only request.

```sh
QUANT_AI_ALPACA_DATA_ENABLED=1 .venv/bin/python -m quant_ai.data update \
  --watchlist config/iex-watchlist.toml --allow-alpaca --days 30
unset ALPACA_DATA_KEY_ID ALPACA_DATA_SECRET
```

IEX volume reflects one venue. Liquidity and unusual-volume comparisons can
differ materially from consolidated US volume. The adapter uses raw prices
and has no corporate action feed. It serves 1m, 5m, 15m and 1d on the regular
session grid and applies a 15-minute availability buffer. Access and historical
depth depend on the account's data entitlement.
