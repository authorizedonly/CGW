"""Fixed-snapshot, sticky-IV hypothetical index scenarios; not dealer positions."""

import math
import os
from datetime import datetime, timezone


def _sign(x):
    return (x > 0) - (x < 0)


def find_crossings(fn, grid, price_tolerance=1e-7):
    """Locate bracketed sign changes, including exact zeros, never touches/plateaus.

    Grid resolution bounds detection: an even number of crossings between two
    samples cannot be detected. Return all detected sign-changing roots.
    """
    if (
        len(grid) < 3
        or any(not math.isfinite(x) for x in grid)
        or any(a >= b for a, b in zip(grid, grid[1:]))
    ):
        raise ValueError("grid must be finite and strictly increasing")
    values = [fn(x) for x in grid]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("nonfinite profile")
    nonzero = [i for i, v in enumerate(values) if v != 0]
    roots = []
    for i, j in zip(nonzero, nonzero[1:]):
        if _sign(values[i]) == _sign(values[j]):
            continue
        # Multiple consecutive zeros make the crossing interval ambiguous.
        if j - i > 2:
            raise ValueError("ambiguous zero plateau")
        lo, hi, left = grid[i], grid[j], values[i]
        if j - i == 2:
            root = grid[i + 1]
        else:
            for _ in range(100):
                mid = (lo + hi) / 2
                val = fn(mid)
                if not math.isfinite(val):
                    raise ValueError("nonfinite root evaluation")
                if val == 0:
                    lo = hi = mid
                    break
                if _sign(val) == _sign(left):
                    lo, left = mid, val
                else:
                    hi = mid
                if hi - lo <= price_tolerance:
                    break
            root = (lo + hi) / 2
        roots.append(
            {
                "price": root,
                "below": "positive" if values[i] > 0 else "negative",
                "above": "positive" if values[j] > 0 else "negative",
                "bracket": [grid[i], grid[j]],
                "residual": fn(root),
            }
        )
    return roots, values


def prepare(snapshot):
    """Validate instrument ledger and freeze the precise existing model instant."""
    if snapshot.get("source") != "Deribit" or not snapshot.get("estimated"):
        raise ValueError("source has no supported model ledger")
    ledger = snapshot.get("instrument_ledger")
    if not isinstance(ledger, list) or not ledger:
        raise ValueError("instrument ledger missing")
    coverage = snapshot.get("coverage") or {}
    if (
        coverage.get("included_rows") != len(ledger)
        or coverage.get("missing_summary") != 0
        or not isinstance(coverage.get("zero_oi"), int)
        or coverage.get("active") != len(ledger) + coverage.get("zero_oi", -1)
    ):
        raise ValueError("incomplete ledger coverage")
    timestamp = datetime.fromisoformat(snapshot["observedAt"].replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("snapshot time has no timezone")
    spot = float(snapshot["squeezeLevels"]["currentPrice"])
    if not math.isfinite(spot) or spot <= 0:
        raise ValueError("invalid index")
    rows, seen = [], set()
    for r in ledger:
        name = r["instrument"]
        if name in seen or not name.startswith(snapshot.get("asset", name.split("-")[0]) + "-"):
            raise ValueError("duplicate or mixed asset")
        seen.add(name)
        strike, oi, forward, iv, expiry, index, size = (
            float(r[k])
            for k in (
                "strike",
                "oi_base",
                "forward",
                "mark_iv_percent",
                "expiry_ms",
                "index",
                "contract_size_base",
            )
        )
        if (
            not all(math.isfinite(x) for x in (strike, oi, forward, iv, expiry, index, size))
            or min(strike, oi, forward, iv, index, size) <= 0
            or index != spot
            or r["side"] not in ("C", "P")
        ):
            raise ValueError("invalid ledger input")
        years = (expiry / 1000 - timestamp.timestamp()) / (365 * 86400)
        if years <= 0:
            raise ValueError("expired instrument")
        rows.append(
            (
                strike,
                oi,
                forward / spot,
                iv / 100,
                years,
                1 if r["side"] == "C" else -1,
                r["signed_gex"],
            )
        )
    return spot, rows


def exposures(spot, rows):
    """USD delta-equivalent per 1% index move, for given frozen rows."""
    if not math.isfinite(spot) or spot <= 0:
        raise ValueError("scenario index must be positive")
    calls, puts = [], []
    for strike, oi, ratio, sigma, years, side, _ in rows:
        fwd = spot * ratio
        voltime = sigma * math.sqrt(years)
        d1 = (math.log(fwd / strike) + 0.5 * voltime * voltime) / voltime
        gamma_fwd = math.exp(-0.5 * d1 * d1) / (fwd * voltime * math.sqrt(2 * math.pi))
        value = gamma_fwd * ratio**2 * oi * spot**2 * 0.01
        (calls if side == 1 else puts).append(value if side == 1 else -value)
    return math.fsum(calls), math.fsum(puts)


def calculate(snapshot, asset, range_fraction=None, steps=None, zero_fraction=None):
    """Returns scenarios for valid ledger. Publication needs independently fresh fields."""
    range_fraction = (
        float(os.getenv("GEX_SCENARIO_RANGE", ".20")) if range_fraction is None else range_fraction
    )
    steps = int(os.getenv("GEX_SCENARIO_STEPS", "201")) if steps is None else steps
    zero_fraction = (
        float(os.getenv("GEX_ZERO_TOLERANCE", ".01")) if zero_fraction is None else zero_fraction
    )
    if (
        not 0 < range_fraction < 0.9
        or not 21 <= steps <= 2001
        or steps % 2 != 1
        or not 0 <= zero_fraction <= 0.1
    ):
        raise ValueError("invalid scenario configuration")
    spot, rows = prepare(dict(snapshot, asset=asset))
    current_call, current_put = exposures(spot, rows)
    expected_call = float(snapshot["metrics"]["callGamma"])
    expected_put = float(snapshot["metrics"]["putGamma"])
    # Every row must reproduce its original archived contribution, not merely
    # cancel an opposite error elsewhere in aggregate.
    for row in rows:
        single_call, single_put = exposures(spot, [row])
        if not math.isclose(single_call + single_put, float(row[-1]), rel_tol=1e-9, abs_tol=1e-6):
            raise ValueError("instrument reconciliation failed")
    # Same fixed instant, model, OI units and sign convention as the report.
    for actual, expected in ((current_call, expected_call), (current_put, expected_put)):
        if not math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-6):
            raise ValueError("current spot reconciliation failed")
    if not math.isclose(
        current_call + current_put,
        float(snapshot["metrics"]["netGamma"]),
        rel_tol=1e-9,
        abs_tol=1e-6,
    ):
        raise ValueError("current net reconciliation failed")
    grid = [
        spot * (1 - range_fraction + 2 * range_fraction * i / (steps - 1)) for i in range(steps)
    ]

    def fn(s):
        call, put = exposures(s, rows)
        return call + put

    roots, values = find_crossings(fn, grid, max(1e-8, spot * 1e-10))
    gross = current_call - current_put
    if not math.isfinite(gross) or gross <= 1e-8:
        raise ValueError("gamma exposure is numerically negligible")
    for root in roots:
        # A bracket alone is not enough when the profile is numerically tiny.
        # Check the model at the returned level, and refuse ill-conditioned roots.
        if abs(root["residual"]) > max(1e-8, gross * 1e-7):
            raise ValueError("root residual exceeds tolerance")
        if max(abs(fn(root["bracket"][0])), abs(fn(root["bracket"][1]))) < gross * 1e-12:
            raise ValueError("root sign is numerically weak")
    threshold = gross * zero_fraction
    net = current_call + current_put
    regime = "Transition" if abs(net) <= threshold else "Positive" if net > 0 else "Negative"
    distances = sorted((abs(r["price"] - spot), r["price"], r) for r in roots)
    primary = distances[0][2] if distances else None
    ambiguous = len(distances) > 1 and math.isclose(
        distances[0][0], distances[1][0], rel_tol=0, abs_tol=spot * 1e-8
    )
    if ambiguous:
        primary = None
    quality = snapshot.get("quality") or {}
    # Missing field timestamps cannot establish freshness; 8-hour-delayed OI
    # is explicitly not made real-time by the retrieval timestamp.
    reliable = False
    try:

        def parse_time(value):
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timezone required")
            return parsed.astimezone(timezone.utc)

        collected = parse_time(snapshot["observedAt"])
        market_age = (collected - parse_time(quality["market_timestamp"])).total_seconds()
        oi_age = (collected - parse_time(quality["oi_observation_timestamp"])).total_seconds()
        # These must be actual field observation times, not retrieval timestamps.
        reliable = (
            quality.get("status") == "HEALTHY"
            and quality.get("greeks_verified") is True
            and 0 <= market_age <= 90
            and 8 * 3600 <= oi_age <= 9 * 3600
        )
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    evidence = quality.get("scenario_evidence") or {}
    bounded = (
        quality.get("status") == "DEGRADED"
        and evidence.get("method") == "bounded_mark_stream_v1"
        and evidence.get("complete") is True
        and evidence.get("oi_matched") is True
        and isinstance(evidence.get("event_age_max_seconds"), (int, float))
        and -5 <= evidence["event_age_max_seconds"] <= 90
        and isinstance(evidence.get("window_seconds"), (int, float))
        and 0 <= evidence["window_seconds"] <= 90
        and isinstance(evidence.get("index_drift_fraction"), (int, float))
        and 0 <= evidence["index_drift_fraction"] <= 0.005
        and isinstance(evidence.get("max_forward_drift_fraction"), (int, float))
        and 0 <= evidence["max_forward_drift_fraction"] <= 0.005
    )
    # Stress IV globally and by option side +/- 2 volatility points, plus
    # forwards +/- 0.5%; require stable count, direction and bounded movement.
    # This is a limited scenario check, not a guarantee.
    stability = False
    if bounded:
        stability = True
        cases = (
            (0.02, 0, None),
            (-0.02, 0, None),
            (0, 0.005, None),
            (0, -0.005, None),
            (0.02, 0, 1),
            (-0.02, 0, 1),
            (0.02, 0, -1),
            (-0.02, 0, -1),
        )
        for iv_shift, forward_shift, target_side in cases:
            stressed = [
                (
                    k,
                    oi,
                    ratio * (1 + forward_shift),
                    sigma + (iv_shift if target_side is None or side == target_side else 0),
                    years,
                    side,
                    old,
                )
                for k, oi, ratio, sigma, years, side, old in rows
            ]
            if any(r[3] <= 0 for r in stressed):
                stability = False
                break

            def stress_fn(s):
                c, p = exposures(s, stressed)
                return c + p

            stress_net = stress_fn(spot)
            if regime != "Transition" and _sign(stress_net) != _sign(net):
                stability = False
                break
            stress_roots, _ = find_crossings(stress_fn, grid, max(1e-8, spot * 1e-10))
            if len(stress_roots) != len(roots):
                stability = False
                break
            for i, (root, stressed_root) in enumerate(zip(roots, stress_roots)):
                gaps = [
                    abs(root["price"] - other["price"]) for j, other in enumerate(roots) if i != j
                ]
                max_move = min(spot * 0.01, min(gaps) * 0.25) if gaps else spot * 0.01
                if (
                    abs(root["price"] - stressed_root["price"]) > max_move
                    or root["below"] != stressed_root["below"]
                    or root["above"] != stressed_root["above"]
                ):
                    stability = False
                    break
            if not stability:
                break
        reliable = stability and not ambiguous
    return {
        "spot": spot,
        "grid": grid,
        "values": values,
        "roots": roots,
        "primary": primary,
        "ambiguous": ambiguous,
        "regime": regime,
        "reliable": reliable,
        "stability_checked": bool(bounded),
        "stability_passed": stability,
        "zero_fraction": zero_fraction,
        "range": [grid[0], grid[-1]],
        "current_net": net,
        "current_gross": gross,
    }
