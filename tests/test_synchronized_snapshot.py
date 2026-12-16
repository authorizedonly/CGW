import copy
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from test_gamma_profile import snapshot

import bot
import gamma_profile
import synchronized_snapshot as sync


def inputs(asset="BTC"):
    first = snapshot(asset)
    first["quality"] = {"status": "DEGRADED", "collection_started_at": "2025-12-31T23:59:50+00:00"}
    last = copy.deepcopy(first)
    marks = [
        {
            "instrument_name": r["instrument"],
            "iv": r["mark_iv_percent"] / 100,
            "timestamp": datetime(2025, 12, 31, 23, 59, 58, tzinfo=timezone.utc).timestamp() * 1000,
        }
        for r in first["instrument_ledger"]
    ]
    return first, last, marks, {"succeeded": 0, "skipped": 0, "failures": []}


class SynchronizedTests(unittest.TestCase):
    def test_full_snapshot_reconciles_both_assets(self):
        for asset in ("BTC", "ETH"):
            first, last, marks, fallback = inputs(asset)
            before = copy.deepcopy((first, last, marks))
            data = sync.assemble(asset, first, last, marks, fallback)
            self.assertEqual((first, last, marks), before)
            self.assertEqual(data["quality"]["status"], "DEGRADED")
            self.assertIsNone(data["quality"]["market_timestamp"])
            self.assertIsNone(data["quality"]["oi_observation_timestamp"])
            self.assertEqual(data["quality"]["scenario_evidence"]["window_seconds"], 10)
            scenario = gamma_profile.calculate(data, asset)
            self.assertAlmostEqual(scenario["current_net"], data["metrics"]["netGamma"])
            self.assertTrue(scenario["stability_checked"])
            data["gamma_scenario"] = scenario
            text = bot.build_message(asset, data)
            self.assertIn("asynchronous", text)
            self.assertIn("8-hour reporting delay", text)
            self.assertLess(len(text.encode("utf-16-le")) // 2 + 400, 2000)

    def test_reject_missing_duplicates_stale_oi_and_out_of_window(self):
        for mutation in (
            "missing",
            "duplicate",
            "stale",
            "oi",
            "metadata",
            "window",
            "fallback",
            "mixed",
            "index_drift",
            "forward_drift",
        ):
            first, last, marks, fallback = inputs()
            if mutation == "missing":
                marks.pop()
            if mutation == "duplicate":
                marks.append(marks[0])
            if mutation == "stale":
                marks[0]["timestamp"] -= 100_000
            if mutation == "oi":
                last["instrument_ledger"][0]["oi_base"] += 1
            if mutation == "metadata":
                last["instrument_ledger"][0]["strike"] += 1
            if mutation == "window":
                first["quality"]["collection_started_at"] = "2025-12-31T23:50:00+00:00"
            if mutation == "fallback":
                fallback["failures"] = ["error"]
            if mutation == "mixed":
                last["instrument_ledger"][0]["instrument"] = "ETH-X"
            if mutation == "index_drift":
                last["squeezeLevels"]["currentPrice"] *= 1.02
            if mutation == "forward_drift":
                last["instrument_ledger"][0]["forward"] *= 1.02
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                sync.assemble("BTC", first, last, marks, fallback)

    def test_unstable_scenario_stays_unavailable(self):
        data = sync.assemble("BTC", *inputs())
        original = gamma_profile.find_crossings
        calls = [0]

        def changes_roots(fn, grid, price_tolerance):
            calls[0] += 1
            if calls[0] > 1:
                return ([{"price": grid[1], "below": "negative", "above": "positive"}], [])
            return original(fn, grid, price_tolerance)

        with patch("gamma_profile.find_crossings", side_effect=changes_roots):
            result = gamma_profile.calculate(data, "BTC")
        self.assertFalse(result["reliable"])
        self.assertFalse(result["stability_passed"])
        self.assertIn("Unavailable", "\n".join(bot.scenario_report(result)))

    def test_snapshot_fingerprint_changes_with_scenario(self):
        data = sync.assemble("BTC", *inputs())
        data["gamma_scenario"] = None
        a = bot.snapshot_fingerprint(data)
        data["gamma_scenario"] = {"reliable": True}
        self.assertNotEqual(a, bot.snapshot_fingerprint(data))


if __name__ == "__main__":
    unittest.main()
