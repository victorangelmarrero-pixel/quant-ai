# Robinhood crypto execution-cost verification (2026-11-30, read-only GET probes)

Method: authenticated read-only GETs to the two allowlisted market-data endpoints (no order endpoints touched), 2026-11-30 ~05:33 UTC, BTC/USD and ETH/USD, plus 4 earlier logged collector rows in `data/quotes/`.

## Observations
- `best_bid_ask` BTC: bid 59,514-59,522 / ask 60,634-60,642 => spread ~186 bps (half-spread ~93 bps), stable across three samples; ETH ~188 bps. Collector rows from earlier show the same ~187-189 bps.
- `estimated_price` (side bid, ask or both; $5 to $5,000 notional) returned ~60,082-60,086 BTC and ~1,673.7-1,674.0 ETH for BOTH sides, i.e. approximately the mid of the best bid/ask (60,081). Bid and ask rows were nearly identical.
- Size dependence: price rose only ~5 bps from $5 to $5,000 notional (BTC 60,082.6 -> 60,086.0). No evidence of large order-size-dependent markup at these sizes.
- Coinbase candle comparisons in the collector were against a candle ~3.8 h stale and are not valid evidence; they must be replaced with synchronized live quotes (done in the readiness gate, see T2).

## Interpretation (UNVERIFIED, stated as such)
- The ~187 bps best_bid_ask spread is consistent with Robinhood's spread-based pricing (no explicit commission), where the quoted bid/ask already embed the markup around a reference mid. The `estimated_price` endpoint appears to return a mid-like reference, NOT an executable price on either side.
- Whether best_bid_ask is executable cannot be verified without placing an order, which is forbidden. Therefore quote prices are treated as INDICATIVE; the conservative assumption is that a market buy fills at the ask and a sell at the bid.
- Provider-side quote timestamps are not provided; age is measured from local receipt time.

## Cost-model decision
- Quote-backed fills: buy at observed ask, sell at observed bid. The spread is the cost; do NOT also add a modeled half-spread or an explicit fee (that would double-count). Keep a small slippage allowance (15 bps) as a conservative buffer for indicative-quote risk. Remove the $0.05 fixed friction only if Robinhood's published fee schedule (no commission) is confirmed; until confirmed keep a 0 bps explicit fee but flag `FEE_SCHEDULE_UNVERIFIED` in each fill record.
- ASSUMED fills (no fresh quote): use the observed half-spread (>= 93 bps) instead of the previous 15 bps, plus 15 bps slippage. The previous 60 bps fee + 15 bps spread assumption (75 bps) understated the observed round-trip spread (~187 bps).
- Effect: round-trip cost ~190-220 bps. A strategy needs net edge above this per round trip; many hourly signals will be rejected by the existing edge-versus-cost gate. That is the expected, honest outcome.
