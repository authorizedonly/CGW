import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

import bot
import sources


class ForensicTests(unittest.TestCase):
    def test_hand_calculation_and_reconciliation(self):
        data = sources.estimate(
            "BTC",
            "Deribit",
            [
                (49000.0, "C", 2.0, 0.0001, 50000.0, "2030-01-01"),
                (49000.0, "P", 1.0, 0.0002, 50000.0, "2030-01-01"),
                (51000.0, "C", 3.0, 0.0001, 50000.0, "2030-02-01"),
            ],
        )
        self.assertEqual(data["metrics"]["callGamma"], 12500.0)
        self.assertEqual(data["metrics"]["putGamma"], -5000.0)
        self.assertEqual(data["metrics"]["grossGamma"], 17500.0)
        self.assertEqual(data["metrics"]["netGamma"], 7500.0)
        self.assertAlmostEqual(sum(row["call"] + row["put"] for row in data["profile"]), 7500.0)
        self.assertAlmostEqual(
            sum(row["call"] + row["put"] for row in data["expiry_profile"]), 7500.0
        )
        self.assertEqual(data["metrics"]["putCallRatio"], 1 / 5)

    def test_archival_includes_public_response_and_retrieval_time(self):
        response = Mock()
        response.json.return_value = {"result": [{"open_interest": 2.0}]}
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {"RAW_SNAPSHOT_DIR": directory}),
            patch("sources.requests.get", return_value=response),
        ):
            self.assertEqual(
                sources.get_json("https://public.example/api", {"currency": "BTC"}),
                response.json.return_value,
            )
            paths = os.listdir(directory)
            self.assertEqual(len(paths), 1)
            with open(os.path.join(directory, paths[0])) as f:
                record = json.load(f)
            self.assertIn("retrieved_at", record)
            self.assertEqual(record["response"]["result"][0]["open_interest"], 2)
            self.assertNotIn("headers", record)

    def test_request_failure_does_not_use_snapshot(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {"RAW_SNAPSHOT_DIR": directory}),
            patch("sources.requests.get", side_effect=requests.Timeout()),
        ):
            with self.assertRaises(requests.Timeout):
                sources.get_json("https://public.example/api", {})
            self.assertEqual(os.listdir(directory), [])

    @patch("sources.get_json")
    def test_duplicate_instrument_rejected(self, get):
        row = {
            "instrument_name": "BTC-30DEC30-100-C",
            "underlying_price": 100,
            "open_interest": 2,
            "mark_iv": 50,
        }
        from datetime import datetime, timezone

        expiry = int(datetime(2030, 12, 30, 8, tzinfo=timezone.utc).timestamp() * 1000)
        inst = {
            "instrument_name": row["instrument_name"],
            "is_active": True,
            "state": "open",
            "kind": "option",
            "base_currency": "BTC",
            "strike": 100,
            "contract_size": 1,
            "option_type": "call",
            "expiration_timestamp": expiry,
        }
        get.side_effect = [
            {"result": [inst]},
            {"result": {"index_price": 100}},
            {"result": [row, row]},
        ]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            sources.deribit("BTC")

    def test_delayed_quality_in_both_assets(self):
        for asset in ("BTC", "ETH"):
            data = sources.estimate(
                asset, "Deribit", [(100.0, "C", 2.0, 0.01, 100.0, "2030-01-01")]
            )
            report = bot.build_message(asset, data)
            self.assertIn("DATA QUALITY: DEGRADED", report)
            self.assertIn("8-hour reporting delay", report)
            self.assertIn("Underlying median", report)
            self.assertIn("Actual dealer positioning is unknown", report)
            self.assertNotIn("Gamma Flip:", report)
            self.assertLess(len(report) + 400, 2000)

    def test_deribit_metadata_join_and_forward_to_index_model(self):
        from datetime import datetime, timezone

        expiry = int(datetime(2030, 12, 30, 8, tzinfo=timezone.utc).timestamp() * 1000)
        meta = {
            "instrument_name": "BTC-30DEC30-100-C",
            "is_active": True,
            "state": "open",
            "kind": "option",
            "base_currency": "BTC",
            "strike": 100,
            "contract_size": 0.1,
            "option_type": "call",
            "expiration_timestamp": expiry,
        }
        summary = {
            "instrument_name": meta["instrument_name"],
            "underlying_price": 110,
            "open_interest": 2,
            "mark_iv": 50,
        }
        with patch(
            "sources.get_json",
            side_effect=[
                {"result": [meta]},
                {"result": {"index_price": 100}},
                {"result": [summary]},
            ],
        ):
            data = sources.deribit("BTC")
        row = data["instrument_ledger"][0]
        self.assertEqual(data["squeezeLevels"]["currentPrice"], 100)
        self.assertAlmostEqual(row["gamma_spot_model"], row["gamma_forward"] * 1.1**2)
        # OI already in base currency: no second contract multiplier.
        self.assertAlmostEqual(
            data["metrics"]["netGamma"], row["gamma_spot_model"] * 2 * 100**2 * 0.01
        )
        self.assertEqual(data["coverage"]["active"], 1)
        self.assertEqual(data["quality"]["status"], "DEGRADED")
        with patch(
            "sources.get_json",
            side_effect=[{"result": [meta]}, {"result": {"index_price": 100}}, {"result": []}],
        ):
            with self.assertRaisesRegex(ValueError, "incomplete chain"):
                sources.deribit("BTC")

    @patch("bot.sources.bybit")
    @patch("bot.sources.deribit", side_effect=requests.Timeout())
    def test_unverified_bybit_not_used_by_default(self, deribit, bybit):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                bot.get_gamma_data("BTC")
        bybit.assert_not_called()

    def test_invalid_metadata_and_missing_data_fail_closed(self):
        from datetime import datetime, timezone

        expiry = int(datetime(2030, 12, 30, 8, tzinfo=timezone.utc).timestamp() * 1000)
        meta = {
            "instrument_name": "ETH-30DEC30-100-P",
            "is_active": True,
            "state": "open",
            "kind": "option",
            "base_currency": "ETH",
            "strike": 100,
            "contract_size": 1,
            "option_type": "put",
            "expiration_timestamp": expiry,
        }
        item = {
            "instrument_name": meta["instrument_name"],
            "underlying_price": 100,
            "open_interest": 2,
        }
        with patch(
            "sources.get_json",
            side_effect=[{"result": [meta]}, {"result": {"index_price": 100}}, {"result": [item]}],
        ):
            with self.assertRaisesRegex(ValueError, "missing forward or IV"):
                sources.deribit("ETH")
        meta["contract_size"] = None
        with patch(
            "sources.get_json",
            side_effect=[{"result": [meta]}, {"result": {"index_price": 100}}, {"result": [item]}],
        ):
            with self.assertRaisesRegex(ValueError, "invalid instrument metadata"):
                sources.deribit("ETH")

    def test_snapshot_dedup_hash_detects_oi_changes(self):
        data = sources.estimate("BTC", "Deribit", [(100.0, "C", 2.0, 0.01, 100.0, "2030-01-01")])
        first = bot.snapshot_fingerprint(data)
        data["observedAt"] = "2031-01-01T00:00:00Z"
        self.assertEqual(first, bot.snapshot_fingerprint(data))
        data["metrics"]["netGamma"] += 1
        self.assertNotEqual(first, bot.snapshot_fingerprint(data))

    def test_archive_calculation_keeps_ledger(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {"RAW_SNAPSHOT_DIR": directory}),
        ):
            data = {
                "instrument_ledger": [{"instrument": "BTC-X", "oi_base": 2}],
                "metrics": {"netGamma": 1},
            }
            sources.archive_calculation("BTC", data)
            with open(os.path.join(directory, os.listdir(directory)[0])) as f:
                archived = json.load(f)
            self.assertEqual(archived["snapshot"]["instrument_ledger"][0]["oi_base"], 2)

    def test_delay_notice_not_imputed_to_bybit(self):
        data = sources.estimate("ETH", "Bybit", [(100.0, "P", 2.0, 0.01, 100.0, "2030-01-01")])
        report = bot.build_message("ETH", data)
        self.assertIn("Bybit OI delay is unverified", report)
        self.assertNotIn("8-hour reporting delay", report)


if __name__ == "__main__":
    unittest.main()
