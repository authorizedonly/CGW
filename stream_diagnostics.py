"""Read-only, public-data evidence for full-chain mark-IV freshness."""

import json
import sys
from datetime import datetime, timezone

import requests

import market_stream
import sources


def main():
    out = []
    ok = True
    for asset in ("BTC", "ETH"):
        try:
            data = sources.deribit(asset)
            marks, received = market_stream.collect_marks(
                asset, expected_names=[r["instrument"] for r in data["instrument_ledger"]]
            )
            initial = market_stream.compare_marks(data, marks, received)
            marks, fallback = market_stream.fill_missing_marks(data, marks)
            after = market_stream.compare_marks(data, marks, datetime.now(timezone.utc))
            result = {"stream_only": initial, "ticker_fallback": fallback, "after_fallback": after}
            out.append({"asset": asset, "snapshot_retrieved_at": data["observedAt"], **result})
            ok &= (
                after["complete_and_consistent"]
                and not fallback["failures"]
                and not fallback["skipped"]
            )
        except (requests.RequestException, ValueError, TypeError, KeyError, OSError) as exc:
            out.append({"asset": asset, "error": type(exc).__name__, "detail": str(exc)[:300]})
            ok = False
    print(json.dumps(out, indent=2, allow_nan=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
