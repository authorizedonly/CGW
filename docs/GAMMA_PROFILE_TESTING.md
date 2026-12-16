# Gamma profile: test report and acceptance status

## What changed

Before: one signed OI-weighted current-index calculation, strike and expiry aggregates, and no hypothetical index repricing or defensible flip. After: a separate frozen-snapshot scenario engine, bisection sign-change search, current-spot and per-instrument reconciliation, configurable model tolerance, distance/report formatting, and conditional static/interactive profile generation. The existing strike image now states when zero gamma is unavailable. The existing 2D/3D images and interactive 3D remain. The runtime embeds no profile level or profile image until quality gates pass. This is intentionally **not a fully operational live zero-gamma feature**.

## Tests

`python -m unittest discover -s tests -q`: 49 tests passed. Synthetic tests exercise the core model for BTC/ETH with fixed expiry and base-coin OI, current and per-row reconciliation, contract-size invariance, exact and bracketed zero, crossings in both directions, multiple crossings, no crossing and zero touch, ambiguous zero plateau, invalid inputs, expired/duplicated/mixed instruments, missing chain, stale/missing metadata, report text and conditional PNG/HTML generation. These tests verify model implementation consistency, not agreement with Deribit's Greeks. Fake healthy metadata in tests is a synthetic fixture, not a claim about production data.

## Live verification

BTC and ETH `get_instruments` requests failed in this sandbox with `requests.exceptions.SSLError` / `SSLZeroReturnError` (TLS EOF). No live option data, exchange Greeks, profile, root, actual Discord preview, or live image could be validated. No root was fabricated. The 8-hour reporting delay is an official exchange limitation; no observation time was inferred from retrieval time.

## Remaining acceptance gaps

- No producer currently supplies trusted per-field freshness and `greeks_verified`, so the production quality gate always blocks the new level and profile images. The baseline adapter sets `DEGRADED` and unknown timestamps. An actual provider-side Greek validation pipeline and synchronized timestamped feeds are still required. It would be unsafe to promote this feature by changing a flag.
- No empirical agreement to Deribit BTC/ETH option gamma, interest rates or numeraire conversion has been demonstrated; the current model is zero-rate proportional-forward, not claimed to replicate the exchange.
- No per-expiry scenario curves or expiry filters were implemented. Current strike/expiry 3D surface is not the hypothetical-price profile.
- Finite uniform grid and bisection cannot guarantee detection of roots between adjacent same-sign samples. Sharp expiries, IV errors and cancellation can move or hide roots; no sensitivity analysis or curvature-based grid guarantee is implemented. Zero plateaus are treated as ambiguous. Numeric tolerances reduce but cannot eliminate instability.
- No durable historical database, WebSocket synchronization, true field timestamps, production freshness validation, live Discord delivery, or proof of all active market coverage. Artifact snapshots are retained 30 days by existing workflow.
- HTML profile references Plotly's CDN and needs internet when opened. The existing offline 3D attachment is unchanged. No current Pages deployment of the new profile is implemented.
- The system is a model of the selected Deribit inverse options under an assumed sign convention, not actual dealer positions, market-wide exposure, support/resistance or a price/volatility forecast.
