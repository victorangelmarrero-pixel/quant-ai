# Robinhood crypto execution-cost verification (2026-11-30, read-only GET probes)

Method: authenticated read-only GETs to the two allowlisted market-data endpoints (no order endpoints touched), 2026-11-30 ~05:33 UTC, BTC/USD and ETH/USD, plus 4 earlier logged collector rows in `data/quotes/`.

## Observations
- `best_bid_ask` BTC: bid 59,514-59,522 / ask 60,634-60,642 => spread ~186 bps (half-spread ~93 bps), stable across three samples; ETH ~188 bps. Collector rows from earlier show the same ~187-189 bps.
- `estimated_price` (side bid, ask or both; $5 to $5,000 notional) returned ~60,082-60,086 BTC and ~1,673.7-1,674.0 ETH for BOTH sides, i.e. approximately the mid of the best bid/ask (60,081). Bid and ask rows were nearly identical.
- Size dependence: price rose only ~5 bps from $5 to $5,000 notional (BTC 60,082.6 -> 60,086.0). No evidence of large order-size-dependent markup at these sizes.
- Coinbase candle comparisons in those historical collector rows were against a candle ~3.8 h stale. The Phase 7 collector now records public Coinbase live bid/ask and the receipt-time difference alongside Robinhood bid/ask. Mid-price differences are reported only when the receipts are at most ten seconds apart.

## Interpretation (UNVERIFIED, stated as such)
- The ~187 bps best_bid_ask spread is consistent with Robinhood's spread-based pricing (no explicit commission), where the quoted bid/ask already embed the markup around a reference mid. The `estimated_price` endpoint appears to return a mid-like reference, NOT an executable price on either side.
- Whether best_bid_ask is executable cannot be verified without placing an order, which is forbidden. Therefore quote prices are treated as INDICATIVE; the conservative assumption is that a market buy fills at the ask and a sell at the bid.
- Provider-side quote timestamps are not provided; age is measured from local receipt time.

## Phase 7 cost model

The checkpoint digest and journal identify cost model `robinhood-indicative-spot-v1`.

- `QUOTE_BACKED` buys at the observed ask multiplied by 1.0015 and sells at the observed bid multiplied by 0.9985. The quote already embeds the spread. The journal itemizes the observed crossing and modeled slippage.
- `ASSUMED` charges a 95 bps half-spread plus 15 bps slippage per side relative to the completed bar or bracket reference.
- Both models use zero explicit fees and zero fixed commission. Each fill carries `FEE_SCHEDULE_UNVERIFIED`. For an unchanged reference price, the assumed round trip costs 220 bps of reference notional. The quote-backed round trip varies with the observed spread and slippage. Existing pre-trade risk and cost gates still apply.
