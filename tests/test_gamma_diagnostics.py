import math
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import gamma_diagnostics as gd


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.ts = self.now.timestamp() * 1000
        self.row = {
            "instrument": "BTC-X-100-C",
            "expiry_ms": self.ts + 365 * 86400 * 1000,
            "strike": 100,
            "side": "C",
            "signed_gex": 1,
        }
        gamma = math.exp(-0.5 * 0.25**2) / (100 * 0.5 * math.sqrt(2 * math.pi))
        self.payload = {
            "result": {
                "instrument_name": self.row["instrument"],
                "timestamp": self.ts,
                "underlying_price": 100,
                "index_price": 100,
                "mark_iv": 50,
                "interest_rate": 0,
                "open_interest": 2,
                "greeks": {"gamma": gamma},
            }
        }

    def test_model_compare_and_unknown_oi_time(self):
        out = gd.compare_ticker(self.row, self.payload, self.now)
        self.assertAlmostEqual(out["relative_difference"], 0)
        self.assertIsNone(out["oi_observation_timestamp"])
        self.assertEqual(out["oi_base"], 2)

    def test_reject_stale_wrong_missing_or_expired(self):
        import copy

        for key, value in [
            ("timestamp", self.ts - 121000),
            ("timestamp", self.ts + 6000),
            ("instrument_name", "ETH-X-100-C"),
            ("greeks", {}),
            ("mark_iv", None),
        ]:
            p = copy.deepcopy(self.payload)
            p["result"][key] = value
            with self.assertRaises(ValueError):
                gd.compare_ticker(self.row, p, self.now)
        row = dict(self.row, expiry_ms=self.ts - 1)
        with self.assertRaises(ValueError):
            gd.compare_ticker(row, self.payload, self.now)

    def test_sampling_distinct_and_bounded(self):
        rows = [
            dict(self.row, instrument=f"BTC-{i}", strike=100 + i, signed_gex=i) for i in range(12)
        ]
        samples = gd.select_samples({"instrument_ledger": rows}, 8)
        self.assertEqual(len(samples), 8)
        self.assertEqual(len({r["instrument"] for r in samples}), 8)
        self.assertEqual(samples[0]["instrument"], "BTC-11")
        with self.assertRaises(ValueError):
            gd.select_samples({"instrument_ledger": rows}, 100)

    @patch("gamma_diagnostics.time.sleep")
    @patch("gamma_diagnostics.compare_ticker")
    @patch("gamma_diagnostics.sources.get_json")
    @patch("gamma_diagnostics.sources.deribit")
    def test_rate_limit_retries_without_marking_verified(self, deribit, get, compare, sleep):
        import requests

        deribit.return_value = {
            "instrument_ledger": [self.row],
            "coverage": {},
            "observedAt": "2026-01-01T00:00:00+00:00",
        }
        response = requests.Response()
        response.status_code = 429
        get.side_effect = [requests.HTTPError(response=response), self.payload]
        compare.return_value = {"instrument": self.row["instrument"]}
        result = gd.diagnose("BTC", 2)
        self.assertEqual(result["matched"], 1)
        self.assertFalse(result["failures"])
        self.assertEqual(get.call_count, 2)
        self.assertNotIn("greeks_verified", result)

    @patch("gamma_diagnostics.time.sleep")
    @patch("gamma_diagnostics.sources.get_json")
    @patch("gamma_diagnostics.sources.deribit")
    def test_partial_failure_does_not_verify(self, deribit, get, sleep):
        from requests import Timeout

        deribit.return_value = {
            "instrument_ledger": [self.row],
            "coverage": {},
            "observedAt": "2026-01-01T00:00:00+00:00",
        }
        get.side_effect = Timeout()
        result = gd.diagnose("BTC", 2)
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["failures"][0]["error"], "Timeout")
        self.assertNotIn("greeks_verified", result)


if __name__ == "__main__":
    unittest.main()
