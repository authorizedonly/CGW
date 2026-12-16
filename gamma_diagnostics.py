"""Read-only Deribit model comparison. This does not enable scenario publishing.

Example: python gamma_diagnostics.py BTC ETH --count 8
Uses one chain request and at most count public/ticker requests per asset.
"""

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone

import requests

import sources


def select_samples(snapshot, count):
    """Mix material exposures and uniformly distributed expiries/strikes."""
    if not 2 <= count <= 30:
        raise ValueError("count must be between 2 and 30")
    ledger = snapshot.get("instrument_ledger") or []
    if not ledger:
        raise ValueError("instrument ledger unavailable")
    ordered = sorted(ledger, key=lambda r: (r["expiry_ms"], r["strike"], r["side"]))
    leaders = sorted(ledger, key=lambda r: abs(r["signed_gex"]), reverse=True)
    selected = []
    seen = set()

    def add(row):
        if row["instrument"] not in seen and len(selected) < count:
            selected.append(row)
            seen.add(row["instrument"])

    # Ensure both call and put contribute to the high-exposure sample.
    for side in ("C", "P"):
        for row in [r for r in leaders if r["side"] == side][: max(1, count // 4)]:
            add(row)
    # Walk the full list so duplicates with leaders do not leave gaps.
    slots = max(1, count - len(selected))
    for i in range(slots):
        add(ordered[round(i * (len(ordered) - 1) / max(slots - 1, 1))])
    for row in ordered:
        add(row)
    return selected


def compare_ticker(row, payload, now=None):
    """Compare our undiscounted forward gamma with a timestamped ticker.

    A ticker timestamp is an exchange event timestamp, NOT proof of each
    field's individual observation time. OI observation time remains unknown.
    """
    now = now or datetime.now(timezone.utc)
    t = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(t, dict) or t.get("instrument_name") != row["instrument"]:
        raise ValueError("missing or mismatched ticker")
    ts = sources.number(t.get("timestamp"))
    forward = sources.number(t.get("underlying_price"))
    iv = sources.number(t.get("mark_iv"))
    index = sources.number(t.get("index_price"))
    gamma = sources.number((t.get("greeks") or {}).get("gamma"))
    oi = sources.number(t.get("open_interest"))
    expiry = sources.number(row.get("expiry_ms"))
    strike = sources.number(row.get("strike"))
    if any(v is None for v in (ts, forward, iv, index, gamma, oi, expiry, strike)):
        raise ValueError("missing ticker timestamp, Greek or inputs")
    if any(v <= 0 for v in (ts, forward, iv, index, expiry, strike)) or gamma < 0 or oi < 0:
        raise ValueError("invalid ticker inputs")
    age = now.timestamp() - ts / 1000
    if age < -5 or age > 120:
        raise ValueError("ticker timestamp stale or in the future")
    years = (expiry - ts) / (1000 * 365 * 86400)
    if years <= 0:
        raise ValueError("expired ticker")
    vt = iv / 100 * math.sqrt(years)
    d1 = (math.log(forward / strike) + vt * vt / 2) / vt
    model = math.exp(-0.5 * d1 * d1) / (forward * vt * math.sqrt(2 * math.pi))
    # Compare forward-input gamma only; not the index-scaled gamma in the bot.
    # Both figures are retained to diagnose the exchange's actual numeraire.
    rate = sources.number(t.get("interest_rate"))
    return {
        "instrument": row["instrument"],
        "ticker_timestamp_ms": int(ts),
        "ticker_age_seconds": round(age, 3),
        "strike": strike,
        "expiry_ms": expiry,
        "index_price": index,
        "forward": forward,
        "mark_iv_percent": iv,
        "interest_rate_source": rate,
        "oi_base": oi,
        "oi_observation_timestamp": None,
        "exchange_gamma": gamma,
        "model_gamma_forward_zero_discount": model,
        "model_gamma_index_proportional_forward": model * (forward / index) ** 2,
        "absolute_difference": abs(gamma - model),
        "relative_difference": abs(gamma - model) / gamma if gamma > 0 else None,
    }


def diagnose(asset, count=8):
    start = datetime.now(timezone.utc)
    snapshot = sources.deribit(asset)
    rows = select_samples(snapshot, count)
    results, failures = [], []
    for row in rows:
        try:
            # Public request budget is shared with chain/index/metadata calls.
            # Pace samples and retry only transient throttling/server errors.
            time.sleep(1)
            for attempt in range(3):
                try:
                    payload = sources.get_json(
                        "https://www.deribit.com/api/v2/public/ticker",
                        {"instrument_name": row["instrument"]},
                    )
                    break
                except requests.HTTPError as exc:
                    status = exc.response.status_code if exc.response is not None else None
                    if status not in (429, 500, 502, 503, 504) or attempt == 2:
                        raise
                    time.sleep(2 ** (attempt + 1))
            results.append(compare_ticker(row, payload))
        except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError) as exc:
            failure = {"instrument": row["instrument"], "error": type(exc).__name__}
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                failure["http_status"] = exc.response.status_code
            failures.append(failure)
    return {
        "asset": asset,
        "started_at_utc": start.isoformat(),
        "snapshot_retrieved_at": snapshot["observedAt"],
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "coverage": snapshot["coverage"],
        "selected": len(rows),
        "matched": len(results),
        "failures": failures,
        "comparisons": results,
        "limitations": [
            "Sampled tickers only; not chain-wide verification.",
            "Ticker timestamp is not a per-field observation timestamp.",
            "OI is reported with an eight-hour delay; exact OI observation time unknown.",
            "Comparison is diagnostic, not permission to publish a zero-gamma level.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", nargs="+", choices=["BTC", "ETH"])
    parser.add_argument("--count", type=int, default=8, help="ticker samples per asset (2–30)")
    args = parser.parse_args()
    outputs, failed = [], False
    for asset in args.assets:
        try:
            result = diagnose(asset, args.count)
            outputs.append(result)
            failed |= bool(result["failures"]) or result["matched"] == 0
        except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError) as exc:
            outputs.append({"asset": asset, "error": type(exc).__name__, "detail": str(exc)[:500]})
            failed = True
    print(json.dumps(outputs, indent=2, allow_nan=False))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
