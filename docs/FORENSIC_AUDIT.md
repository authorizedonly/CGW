# Forensic audit: baseline and root causes

## Layer 1 — observed problems before changes

| Priority | Evidence in baseline | Effect |
|---|---|---|
| P0 | `sources.deribit` uses every summary row without matching active instrument metadata; silently skips invalid rows; accepts duplicate instruments. | Undetected gaps, duplicates or inactive options can distort reported totals. Coverage cannot be verified. |
| P0 | `estimate` calls median of option-specific `underlying_price` spot; some underlyings are futures, not the BTC/USD index. It uses different underlying prices per row. | Displayed price is not necessarily spot; scaling and ATM selection mix forward prices. |
| P1 | Deribit OI is in base coin, already amount-normalized. `estimate` scales `gamma × OI × price² × .01` with call+/put−; no instrument metadata or contract-unit audit. | Correct only if gamma is USD Black-Scholes per coin and OI is already coins. Multiplying by contract size again would double count. Bybit unit compatibility is not verified. |
| P1 | `build_message` describes conditional dealer response, but prior output and charts can be interpreted as observed dealer inventory. | GEX sign is assumed, not proof of dealer positioning or volatility. Gamma flip is not calculated. |
| P2 | REST summary retrieval is labeled `Retrieved`; no OI delay disclosure; no field-level source timestamp in summary. | Timestamp does not prove OI, IV, or underlying are current. Deribit documents OI delayed 8 hours. |
| P2 | REST response is not saved; no history or response hashes. Workflow triggers at 08:17 and 20:17 WIB. No WebSocket or cache. | Cannot establish why snapshots repeat or independently reconstruct a previous figure. No proof that repeats are failures. |
| P3 | `build_message` sends lengthy plain-text output; 2D, 3D charts lack OI delay and health labels. | Hard to read; charts can imply data is live. |
| P4 | Workflow posts new webhook messages and deletes old ones. Network calls have no collection retry and API errors lack classification; Pages optional. | Duplicate posts or missed updates possible; different failure types hard to diagnose. |
| P4 | Existing tests use mocked APIs, no actual raw-chain replay, no metadata/coverage tests or reconciliation tests. | Live endpoint behavior, dimensional and coverage defects can escape detection. |

## Layer 2 — source-to-output and root cause

`Deribit book summary / Bybit tickers → parse names/IV/OI → Black-Scholes (Deribit) / provider gamma (Bybit) → estimate → strike + expiry aggregation → message + PNG + HTML → webhook → state file / optional Pages`.

No websocket, stream reconnection, market data cache, instrument registry, or historical raw storage exists in the baseline. Every run makes fresh REST calls; no evidence supports an assertion that unchanged OI is a failed refresh. BTC and ETH are processed separately. State file stores Discord IDs, not data snapshots.

Deribit documents options OI as underlying-coin amount, and ticker OI as 8-hour delayed; no precise source observation timestamp appears in book summary. See [summary](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency), [ticker](https://docs.deribit.com/subscriptions/market-data/tickerinstrument_nameinterval), [contract size](https://docs.deribit.com/api-reference/market-data/public-get_contract_size). Deribit describes ticker Greeks as Black-Scholes Greeks; mark IV summary is not an exchange gamma. No reliable market-field timestamp accompanies a summary row. `get_instruments` is not used in baseline; websocket lifecycle subscription is therefore not implemented. A short twice-daily ephemeral Actions job does not provide an always-on websocket.

Root correction: preserve public raw responses with collection timestamps, make the delayed OI and unverified freshness unmistakable, add input validation and reconciliation, distinguish exact expiry coverage from unknown active coverage, and label all outputs as assumption-based. Do not call an unaudited calculation healthy. Bybit remains unverified and cannot safely be claimed as dimensionally normalized until its option units and freshness are independently established.

## Layer 3 — design decisions and limits

Use current REST architecture for twice-daily snapshots, not an always-on websocket falsely portrayed as live. Public responses archived as workflow artifacts, never secrets; retrieval time is not exchange observation time. Mark status DEGRADED because OI delay and per-field timestamps cannot be verified from this endpoint. Reject structurally invalid/duplicate rows; validate expiry and record exclusion counts. Keep static and interactive charts tied to the same derived object. Do not invent gamma flip or a dealer inventory. Instrument metadata, active-universe coverage, full synchronization, retry classification, update detection/edit-in-place, realtime streams and multi-time live comparisons remain open unless separately verified.

Dimensional hand example: gamma 0.0001 per USD, OI 2 BTC, spot 50,000 USD/BTC gives 0.0001 × 2 × 50,000² × .01 = 5,000 USD per 1% price move, before assumed sign. Gross is call + absolute put. BTC OI already in BTC; contract_size is not multiplied again. This tests arithmetic, not exchange Greek convention or forwards versus spot.

## Layer 4 — implementation and remaining acceptance gaps

Added delayed-OI/unknown source-time warnings to report, 2D and 3D, quality status DEGRADED, gross gamma, included-row count, duplicate-name rejection, public raw-response archival with timestamps, and explicit median-underlying label. These are risk mitigations, not complete forensic remediation. Deribit option `underlying_price` may be a forward used for IV; it is not verified spot, and calculating gamma and USD exposure with that value remains a model approximation, not the requested common-index calculation. The gross/total is not independently reconciled against a full active metadata universe. Expired and malformed rows can still be silently omitted in adapters before estimate. Bybit gamma/OI units remain unverified; fallback remains present for compatibility but its values are not certified. The retrieval clock is not source market time, so data is always DEGRADED, never HEALTHY. No invented OI observation time is reported.

Not implemented: live WebSockets/reconnection, active instrument registry/metadata join, full per-instrument provenance ledger, snapshots replay, independent live calculation, systematic expiry reconciliation, update fingerprint/edit-in-place, embedding or durable historical database, separate source-time tracking, live parity with other platforms. No 8-hour observation time is calculated from the clock. `raw-snapshots` workflow artifacts expire after 30 days, do not persist across workflow runs by themselves, and may be unavailable on a killed workflow. They are not permanent storage. Data can be stale or partial despite validation; do not rely on this software for trading.

## Verification report

- Automated: `python -m unittest discover -s tests -q` — 34 passed, including synthetic arithmetic, reconciliation, duplicate rejection, archived payload, timeout and quality-label checks. These are not live-market verification.
- Connectivity attempted for BTC and ETH Deribit `get_book_summary_by_currency`: both failed with `requests.exceptions.SSLError` / `SSLZeroReturnError` in the restricted sandbox. No live raw responses, successive-response comparison, real instrument hand reconciliation, exchange-clock check, or live Discord verification could be performed. Raw response test uses simulated public data only.
- Independent arithmetic check is the worked example above; it does not prove correct market units or completeness.
- Two synthetic BTC and ETH reports and charts can be rendered without credentials. Timestamp on source responses is unavailable; status remains degraded.

## Before and after

Before: GEX in a dense plain-text message with median underlying described as price; no explicit OI delay, no captured public raw response, no gross number. Scheduled messages are sent twice daily irrespective of changes.

After: plain-text message continues to use the existing section hierarchy, adds explicit delayed OI, unknown market timestamps/coverage, gross, and median-underlying label. BTC and ETH use the same builder and quality note. Raw response artifacts have a 30-day retention. Schedule, repeated update behavior, webhook transport and chart calculation remain as before. No Discord embed or edit-in-place was added. This is a partial mitigation rather than full acceptance of the requested overhaul.

## Open items / acceptance decision

Critical gaps remain: reconcile active instrument metadata and immutable per-instrument normalized snapshots; explicitly count and report all rejected rows; unify index versus forward consistently; verify Bybit units and source latency; validate live and historical data, instrument ages and non-cache behavior; prove expiry/strike reconciliation in production; implement snapshot deduplication and durable edits; classify errors and build websocket reconnection if continuous monitoring is actually deployed; implement a comprehensive freshness/coverage quality engine. No claim of a completed audit, correct historical BTC value, real-time feed, dealer exposure, or production readiness is justified. Failure to access the exchange is not evidence of an exchange outage.

## Follow-up implementation: Deribit metadata, common index, ledger

The subsequent revision joins fresh `get_instruments` (state=open, active, inverse BTC/ETH only) to option summaries and `get_index_price`, rejects incomplete joins and invalid positive-OI rows, validates contract size metadata and records zero-OI exclusions. It uses exchange index as the common scale and the option-specific forward for Black-76 gamma, mapped to index gamma under proportional-forward (`dF/dS=F/S`) and sticky-IV assumptions; see README. This is a documented approximation, not proof of historical correctness or actual inventory. Metadata is requested per twice-daily run; the endpoint is cached and rate-limited. It is not a persistent registry or live lifecycle subscriber.

Normalized instrument ledger and aggregates are archived alongside raw responses when configured. Unchanged economic snapshot fingerprints are suppressed per asset; no webhook editing was implemented. Gamma sensitivity to time can still change a fingerprint even if OI does not change. Pages HTML is regenerated even if the Discord message is unchanged; deployment still requires both asset HTML files. Discord and Pages retrieval timestamps may consequently differ. Bybit is opt-in only (`ALLOW_UNVERIFIED_BYBIT=1`) pending verified unit/coverage semantics. Never use this experimental option for trading.

Remaining: registry persistence and lifecycle streaming, real field timestamps and stale-field rejection, metadata cache and clock skew analysis, archive replay and systematic source reconciliation, WebSocket reconnect tests, full quality-state engine, editing persistent Discord dashboards, provider-live tests, and multi-time empirical comparison. Live Deribit access remains blocked in this environment; metadata shape and calculation have only synthetic tests. Fail-closed may reject a valid chain when an exchange omits a summary row or IV, preserving the existing Discord message and marking workflow failure. This is deliberate; it is not proven to work with the live chain.
