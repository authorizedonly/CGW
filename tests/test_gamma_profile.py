import copy
import math
import os
import tempfile
import unittest
from datetime import datetime, timezone

import bot
import gamma_profile as gp


def snapshot(asset="BTC"):
    spot = 100.0
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    expiry = datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp() * 1000
    rows = [
        (90.0, 2.0, 1.02, 0.7, (expiry / 1000 - timestamp.timestamp()) / (365 * 86400), -1, 0),
        (110.0, 3.0, 1.02, 0.7, (expiry / 1000 - timestamp.timestamp()) / (365 * 86400), 1, 0),
    ]
    call, put = gp.exposures(spot, rows)
    ledger = []
    for strike, oi, ratio, vol, years, side, _ in rows:
        ledger.append(
            {
                "instrument": f"{asset}-1JUL26-{int(strike)}-{'C' if side == 1 else 'P'}",
                "strike": strike,
                "side": "C" if side == 1 else "P",
                "expiry_ms": expiry,
                "contract_size_base": 0.1,
                "oi_base": oi,
                "forward": spot * ratio,
                "index": spot,
                "mark_iv_percent": vol * 100,
                "signed_gex": sum(gp.exposures(spot, [(strike, oi, ratio, vol, years, side, 0)])),
            }
        )
    return {
        "source": "Deribit",
        "estimated": True,
        "observedAt": timestamp.isoformat(),
        "squeezeLevels": {"currentPrice": spot},
        "metrics": {
            "callGamma": call,
            "putGamma": put,
            "netGamma": call + put,
            "grossGamma": call - put,
        },
        "quality": {
            "status": "HEALTHY",
            "market_timestamp": timestamp.isoformat(),
            "oi_observation_timestamp": "2025-12-31T16:00:00+00:00",
            "greeks_verified": True,
        },
        "coverage": {"included_rows": 2, "active": 2, "zero_oi": 0, "missing_summary": 0},
        "instrument_ledger": ledger,
    }


class RootTests(unittest.TestCase):
    def test_sign_change_both_directions_and_exact_zero(self):
        for fn, below, above in [
            (lambda x: x - 1.2, "negative", "positive"),
            (lambda x: 1.2 - x, "positive", "negative"),
            (lambda x: x - 1, "negative", "positive"),
        ]:
            roots, _ = gp.find_crossings(fn, [0, 1, 2, 3])
            self.assertEqual(len(roots), 1)
            self.assertAlmostEqual(roots[0]["price"], 1 if fn(1) == 0 else 1.2, places=6)
            self.assertEqual((roots[0]["below"], roots[0]["above"]), (below, above))

    def test_multiple_no_crossing_touch_plateau(self):
        roots, _ = gp.find_crossings(lambda x: (x - 0.5) * (x - 2.5), [0, 1, 2, 3])
        self.assertEqual(len(roots), 2)
        for fn in (lambda x: 1, lambda x: -1, lambda x: (x - 1) ** 2, lambda x: 0):
            self.assertEqual(gp.find_crossings(fn, [0, 1, 2, 3])[0], [])
        with self.assertRaises(ValueError):
            gp.find_crossings(lambda x: -1 if x == 0 else 1 if x == 3 else 0, [0, 1, 2, 3])
        with self.assertRaises(ValueError):
            gp.find_crossings(lambda x: float("nan"), [0, 1, 2])

    def test_known_atm_gamma_and_oi_scaling(self):
        # F = K, sigma = 0.5, T = 1: gamma_F = phi(0.25)/(F*0.5).
        row = (100.0, 2.0, 1.0, 0.5, 1.0, 1, 0.0)
        call, put = gp.exposures(100.0, [row])
        phi = math.exp(-0.5 * 0.25**2) / math.sqrt(2 * math.pi)
        expected = (phi / (100 * 0.5)) * 2 * 100**2 * 0.01
        self.assertAlmostEqual(call, expected)
        self.assertEqual(put, 0)
        call2, _ = gp.exposures(100.0, [(100.0, 4.0, 1.0, 0.5, 1.0, 1, 0.0)])
        self.assertAlmostEqual(call2, 2 * call)
        _, put = gp.exposures(100.0, [(100.0, 2.0, 1.0, 0.5, 1.0, -1, 0.0)])
        self.assertAlmostEqual(put, -call)

    def test_scenario_reconciliation_and_units(self):
        for asset in ("BTC", "ETH"):
            d = snapshot(asset)
            before = copy.deepcopy(d)
            result = gp.calculate(d, asset)
            self.assertEqual(d, before)
            self.assertAlmostEqual(result["current_net"], d["metrics"]["netGamma"])
            self.assertTrue(result["reliable"])
            # Changing contract_size alone must not multiply base-denominated OI.
            d["instrument_ledger"][0]["contract_size_base"] = 10
            self.assertAlmostEqual(gp.calculate(d, asset)["current_net"], result["current_net"])
            self.assertEqual(
                result["regime"], "Positive" if result["current_net"] > 0 else "Negative"
            )

    def test_quality_and_invalid_input(self):
        d = snapshot()
        for field, value in [
            ("status", "DEGRADED"),
            ("market_timestamp", None),
            ("market_timestamp", "2025-01-01T00:00:00+00:00"),
            ("oi_observation_timestamp", None),
            ("greeks_verified", False),
        ]:
            d2 = copy.deepcopy(d)
            d2["quality"][field] = value
            r = gp.calculate(d2, "BTC")
            self.assertFalse(r["reliable"])
            self.assertIn(
                "Unavailable — insufficient data quality", "\n".join(bot.scenario_report(r))
            )
        for mutate in ("duplicate", "missing", "expired", "mixed", "invalid", "reconcile"):
            d2 = copy.deepcopy(d)
            if mutate == "duplicate":
                d2["instrument_ledger"][1]["instrument"] = d2["instrument_ledger"][0]["instrument"]
            if mutate == "missing":
                d2["coverage"]["missing_summary"] = 1
            if mutate == "expired":
                d2["instrument_ledger"][0]["expiry_ms"] = 0
            if mutate == "mixed":
                d2["instrument_ledger"][0]["instrument"] = "ETH-1JUL26-90-P"
            if mutate == "invalid":
                d2["instrument_ledger"][0]["mark_iv_percent"] = None
            if mutate == "reconcile":
                d2["metrics"]["callGamma"] += 1
            with self.assertRaises((ValueError, TypeError)):
                gp.calculate(d2, "BTC")

    def test_report_and_charts(self):
        result = {
            "reliable": True,
            "ambiguous": False,
            "spot": 105,
            "regime": "Positive",
            "range": [80, 120],
            "roots": [{"price": 100, "below": "negative", "above": "positive"}],
            "primary": {"price": 100, "below": "negative", "above": "positive"},
            "grid": [80, 100, 120],
            "values": [-2, 0, 2],
        }
        text = "\n".join(bot.scenario_report(result))
        self.assertIn("+$5 / +5.00%", text)
        self.assertIn("Above", text)
        self.assertIn("Below: negative | Above: positive", text)
        result["roots"].append({"price": 110, "below": "positive", "above": "negative"})
        self.assertIn("Multiple crossings (2)", "\n".join(bot.scenario_report(result)))
        result["roots"], result["primary"] = [], None
        self.assertIn("Not found within", "\n".join(bot.scenario_report(result)))
        result["ambiguous"] = True
        self.assertIn("ambiguous", "\n".join(bot.scenario_report(result)))
        result["ambiguous"] = False
        with tempfile.TemporaryDirectory() as d:
            png = bot.create_scenario_chart("BTC", snapshot(), result, os.path.join(d, "chart.png"))
            html = bot.create_scenario_chart(
                "BTC", snapshot(), result, os.path.join(d, "chart.html"), True
            )
            with open(png, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
            with open(html) as f:
                self.assertIn("MODELLED GAMMA PROFILE", f.read())


if __name__ == "__main__":
    unittest.main()
