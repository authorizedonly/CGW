"""Bounded, explicitly degraded Deribit snapshot assembled from public data.

Event and retrieval times are *not* field observation times. A matched OI is
still delayed and does not establish dealer inventory or freshness of forward.
"""

import math
from datetime import datetime, timezone

import market_stream
import sources


def _utc(text):
    dt = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timezone missing")
    return dt.astimezone(timezone.utc)


def assemble(
    asset, before, after, marks, fallback, *, max_window=90, max_event_age=90, max_price_drift=0.005
):
    """Build new exposures at final retrieval time from one stream IV per row."""
    if (
        asset not in ("BTC", "ETH")
        or before.get("source") != "Deribit"
        or after.get("source") != "Deribit"
    ):
        raise ValueError("unsupported source or asset")
    first, final = before.get("instrument_ledger") or [], after.get("instrument_ledger") or []
    if not first or not final or fallback.get("failures") or fallback.get("skipped"):
        raise ValueError("incomplete stream or ticker fallback")
    b = {r["instrument"]: r for r in first}
    a = {r["instrument"]: r for r in final}
    m = {r["instrument_name"]: r for r in marks}
    if (
        len(b) != len(first)
        or len(a) != len(final)
        or len(m) != len(marks)
        or set(b) != set(a)
        or not set(a) <= set(m)
    ):
        raise ValueError("duplicate or missing instruments")
    for data, ledger in ((before, first), (after, final)):
        c = data.get("coverage") or {}
        if (
            c.get("missing_summary") != 0
            or c.get("included_rows") != len(ledger)
            or not isinstance(c.get("zero_oi"), int)
            or c.get("active") != len(ledger) + c["zero_oi"]
        ):
            raise ValueError("invalid chain coverage")
    if (
        before["coverage"]["active"] != after["coverage"]["active"]
        or before["coverage"]["zero_oi"] != after["coverage"]["zero_oi"]
    ):
        raise ValueError("active universe changed")
    start = _utc(before["quality"]["collection_started_at"])
    end = _utc(after["observedAt"])
    window = (end - start).total_seconds()
    if not 0 <= window <= max_window:
        raise ValueError("collection window exceeded")
    price = sources.number((after.get("squeezeLevels") or {}).get("currentPrice"))
    old_price = sources.number((before.get("squeezeLevels") or {}).get("currentPrice"))
    if price is None or price <= 0 or old_price is None or old_price <= 0:
        raise ValueError("invalid index")
    index_drift = abs(price / old_price - 1)
    if index_drift > max_price_drift:
        raise ValueError("index drift exceeds limit")
    rows, ledger, ages, forward_drifts = [], [], [], []
    for name, item in sorted(a.items()):
        previous, event = b[name], m[name]
        if not name.startswith(asset + "-"):
            raise ValueError("mixed asset")
        for field in ("strike", "side", "expiry_ms", "contract_size_base", "oi_base"):
            if previous.get(field) != item.get(field):
                raise ValueError("instrument metadata or delayed OI changed")
        strike, forward, oi, expiry, size = (
            sources.number(item.get(k))
            for k in ("strike", "forward", "oi_base", "expiry_ms", "contract_size_base")
        )
        iv, timestamp = sources.number(event.get("iv")), sources.number(event.get("timestamp"))
        if any(
            v is None or v <= 0 for v in (strike, forward, oi, expiry, size, iv, timestamp)
        ) or item.get("side") not in ("C", "P"):
            raise ValueError("invalid option input")
        age = end.timestamp() - timestamp / 1000
        if not -5 <= age <= max_event_age:
            raise ValueError("stale or future mark event")
        years = (expiry / 1000 - end.timestamp()) / (365 * 86400)
        if years <= 0:
            raise ValueError("expired instrument")
        old_forward = sources.number(previous.get("forward"))
        if old_forward is None or old_forward <= 0:
            raise ValueError("invalid initial forward")
        forward_drift = abs(forward / old_forward - 1)
        if forward_drift > max_price_drift:
            raise ValueError("forward drift exceeds limit")
        forward_drifts.append(forward_drift)
        voltime = iv * math.sqrt(years)
        d1 = (math.log(forward / strike) + voltime * voltime / 2) / voltime
        gamma_f = math.exp(-0.5 * d1 * d1) / (forward * voltime * math.sqrt(2 * math.pi))
        gamma_s = gamma_f * (forward / price) ** 2
        expiry_date = datetime.fromtimestamp(expiry / 1000, timezone.utc).date().isoformat()
        side = item["side"]
        rows.append((strike, side, oi, gamma_s, price, expiry_date, iv * 100))
        ledger.append(
            {
                **item,
                "index": price,
                "mark_iv_percent": iv * 100,
                "mark_event_timestamp_ms": int(timestamp),
                "mark_source": event.get("source", "stream"),
                "gamma_forward": gamma_f,
                "gamma_spot_model": gamma_s,
                "signed_gex": gamma_s * oi * price**2 * 0.01 * (1 if side == "C" else -1),
            }
        )
        ages.append(age)
    result = sources.estimate(asset, "Deribit", rows)
    result["observedAt"] = after["observedAt"]
    result["coverage"].update(
        {
            "active": after["coverage"]["active"],
            "zero_oi": after["coverage"]["zero_oi"],
            "missing_summary": 0,
        }
    )
    result["quality"].update(
        {
            "status": "DEGRADED",
            "coverage": "Active inverse metadata joined; exchange field timestamps unavailable",
            "collection_started_at": start.isoformat(),
            "collection_finished_at": end.isoformat(),
            "scenario_evidence": {
                "method": "bounded_mark_stream_v1",
                "complete": True,
                "oi_matched": True,
                "event_age_max_seconds": max(ages),
                "window_seconds": window,
                "fallback_count": fallback["succeeded"],
                "index_drift_fraction": index_drift,
                "max_forward_drift_fraction": max(forward_drifts),
            },
        }
    )
    result["price_type"] = "Deribit index"
    result["instrument_ledger"] = ledger
    for key in ("realizedVol", "realizedSource"):
        if key in (before.get("volatilityData") or {}):
            result["volatilityData"][key] = before["volatilityData"][key]
    return result


def acquire(asset, before):
    names = [r["instrument"] for r in before.get("instrument_ledger") or []]
    if not names:
        raise ValueError("no input ledger")
    marks, _ = market_stream.collect_marks(asset, expected_names=names)
    marks, fallback = market_stream.fill_missing_marks(before, marks)
    if fallback.get("failures") or fallback.get("skipped"):
        raise ValueError("ticker fallback incomplete")
    after = sources.deribit(asset)
    return assemble(asset, before, after, marks, fallback)
