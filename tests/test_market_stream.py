import json
import unittest
from datetime import datetime, timezone

import market_stream as ms


class FakeSocket:
    def __init__(self, messages):
        self.messages = iter(json.dumps(m) for m in messages)
        self.closed = False

    def send(self, text):
        self.sent = json.loads(text)

    def settimeout(self, seconds):
        pass

    def recv(self):
        return next(self.messages)

    def close(self):
        self.closed = True


class MarkStreamTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.snapshot = {
            "instrument_ledger": [
                {"instrument": "BTC-A", "mark_iv_percent": 70},
                {"instrument": "BTC-B", "mark_iv_percent": 50},
            ]
        }
        self.marks = [
            {"instrument_name": "BTC-A", "timestamp": self.now.timestamp() * 1000, "iv": 0.7},
            {"instrument_name": "BTC-B", "timestamp": self.now.timestamp() * 1000, "iv": 0.5},
        ]

    def test_initial_snapshot_ack_and_close(self):
        c = "markprice.options.btc_usd"
        sock = FakeSocket(
            [{"params": {"channel": c, "data": self.marks}}, {"id": 1, "result": [c]}]
        )
        marks, _ = ms.collect_marks("BTC", connector=lambda *a, **kw: sock)
        self.assertEqual(marks, self.marks)
        self.assertTrue(sock.closed)
        self.assertEqual(sock.sent["method"], "public/subscribe")

    def test_collects_multiple_frames_and_newer_update(self):
        c = "markprice.options.btc_usd"
        newer = dict(self.marks[0], timestamp=self.marks[0]["timestamp"] + 1, iv=0.71)
        sock = FakeSocket(
            [
                {"params": {"channel": c, "data": [self.marks[0]]}},
                {"id": 1, "result": [c]},
                {"params": {"channel": c, "data": [newer, self.marks[1]]}},
            ]
        )
        result, _ = ms.collect_marks(
            "BTC", expected_names=["BTC-A", "BTC-B"], connector=lambda *a, **kw: sock
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["iv"], 0.71)

    def test_conflicting_same_time_update_is_rejected(self):
        c = "markprice.options.btc_usd"
        bad = dict(self.marks[0], iv=0.8)
        sock = FakeSocket(
            [
                {"id": 1, "result": [c]},
                {"params": {"channel": c, "data": [self.marks[0]]}},
                {"params": {"channel": c, "data": [bad, self.marks[1]]}},
            ]
        )
        with self.assertRaises(ms.StreamError):
            ms.collect_marks(
                "BTC", expected_names=["BTC-A", "BTC-B"], connector=lambda *a, **kw: sock
            )
        self.assertTrue(sock.closed)

    def test_comparison_requires_complete_fresh_and_matching_iv(self):
        self.assertTrue(
            ms.compare_marks(self.snapshot, self.marks, self.now)["complete_and_consistent"]
        )
        self.assertEqual(
            ms.compare_marks(self.snapshot, self.marks[:1], self.now)["counts"]["missing"], 1
        )
        stale = [dict(self.marks[0], timestamp=self.now.timestamp() * 1000 - 91000), self.marks[1]]
        self.assertEqual(
            ms.compare_marks(self.snapshot, stale, self.now)["counts"]["stale_or_future"], 1
        )
        wrong = [dict(self.marks[0], iv=0.8), self.marks[1]]
        self.assertEqual(
            ms.compare_marks(self.snapshot, wrong, self.now)["counts"]["iv_mismatch"], 1
        )
        with self.assertRaises(ms.StreamError):
            ms.compare_marks(self.snapshot, [self.marks[0], self.marks[0]], self.now)

    def test_ack_rejected(self):
        sock = FakeSocket([{"id": 1, "error": {"code": 1}}])
        with self.assertRaises(ms.StreamError):
            ms.collect_marks("ETH", connector=lambda *a, **kw: sock)
        self.assertTrue(sock.closed)


class MissingTickerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.snapshot = {
            "instrument_ledger": [
                {"instrument": "BTC-A", "mark_iv_percent": 70},
                {"instrument": "BTC-B", "mark_iv_percent": 50},
            ]
        }
        self.marks = [
            {"instrument_name": "BTC-A", "timestamp": self.now.timestamp() * 1000, "iv": 0.7}
        ]

    def test_missing_ticker_is_bounded_and_honest(self):
        calls = []

        def fetch(url, params):
            calls.append(params["instrument_name"])
            return {
                "result": {
                    "instrument_name": "BTC-B",
                    "timestamp": self.now.timestamp() * 1000,
                    "mark_iv": 50,
                }
            }

        result, stats = ms.fill_missing_marks(
            self.snapshot, self.marks, fetch=fetch, sleep=lambda x: None, now=lambda: self.now
        )
        self.assertEqual(calls, ["BTC-B"])
        self.assertEqual(stats["succeeded"], 1)
        self.assertTrue(
            ms.compare_marks(self.snapshot, result, self.now)["complete_and_consistent"]
        )
        self.assertEqual(result[-1]["source"], "ticker")
        self.assertNotIn("oi_observation_timestamp", result[-1])
        _, stats = ms.fill_missing_marks(
            self.snapshot, [], max_missing=1, fetch=fetch, sleep=lambda x: None
        )
        self.assertEqual(stats["skipped"], 2)

    def test_stale_missing_ticker_is_not_filled(self):
        def fetch(url, params):
            return {
                "result": {
                    "instrument_name": "BTC-B",
                    "timestamp": (self.now.timestamp() - 91) * 1000,
                    "mark_iv": 50,
                }
            }

        result, stats = ms.fill_missing_marks(
            self.snapshot, self.marks, fetch=fetch, sleep=lambda x: None, now=lambda: self.now
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(stats["succeeded"], 0)
        self.assertEqual(len(stats["failures"]), 1)


if __name__ == "__main__":
    unittest.main()
