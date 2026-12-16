"""Read-only, public-data evidence for full-chain mark-IV freshness."""
import json
import sys
import market_stream
import requests
import sources


def main():
    out = []
    ok = True
    for asset in ('BTC', 'ETH'):
        try:
            data = sources.deribit(asset)
            marks, received = market_stream.collect_marks(
                asset, expected_names=[r['instrument'] for r in data['instrument_ledger']])
            result = market_stream.compare_marks(data, marks, received)
            out.append({'asset': asset, 'snapshot_retrieved_at': data['observedAt'], **result})
            ok &= result['complete_and_consistent']
        except (requests.RequestException, ValueError, TypeError, KeyError, OSError) as exc:
            out.append({'asset': asset, 'error': type(exc).__name__, 'detail': str(exc)[:300]})
            ok = False
    print(json.dumps(out, indent=2, allow_nan=False))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
