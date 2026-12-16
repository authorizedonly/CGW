import math
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import requests

import bot
import sources


class SourcesTests(unittest.TestCase):
    def test_estimate_and_invalid_rows(self):
        data = sources.estimate(
            "BTC",
            "Test",
            [
                (100.0, "C", 2.0, 0.01, 100.0),
                (100.0, "P", 1.0, 0.01, 100.0),
                (200.0, "P", float("nan"), 0.01, 100.0),
            ],
        )
        self.assertAlmostEqual(data["metrics"]["netGamma"], 1.0)
        self.assertEqual(data["metrics"]["putCallRatio"], 0.5)
        self.assertEqual(len(data["profile"]), 1)
        with self.assertRaises(ValueError):
            sources.estimate("BTC", "Test", [])

    @patch("bot.sources.realized_volatility_7d", return_value=40)
    @patch("bot.requests.get")
    def test_cryptogamma_rejects_empty_snapshot_and_tries_fallback(self, get, rv):
        get.return_value.json.return_value = {
            "metrics": {"netGamma": 0, "callGamma": 0, "putGamma": 0},
            "squeezeLevels": {"currentPrice": 0},
        }
        fallback = sources.estimate("BTC", "Deribit", [(100.0, "C", 2.0, 0.01, 100.0)])
        with (
            patch.object(bot, "API_TOKEN", "token"),
            patch.object(bot.sources, "deribit", return_value=fallback),
        ):
            self.assertEqual(bot.get_gamma_data("BTC")["source"], "Deribit")

    @patch("bot.sources.reference_index_price", return_value=100)
    @patch("bot.requests.get")
    def test_cryptogamma_valid_zero_net_and_staleness(self, get, index):
        snapshot = {
            "metrics": {"netGamma": 0, "callGamma": 100, "putGamma": -100},
            "squeezeLevels": {"currentPrice": 100},
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        }
        get.return_value.json.return_value = snapshot
        self.assertEqual(bot.get_cryptogamma("BTC")["source"], "CryptoGamma")
        snapshot["generatedAt"] = "2020-01-01T00:00:00Z"
        with self.assertRaises(ValueError):
            bot.get_cryptogamma("BTC")
        snapshot["generatedAt"] = "invalid"
        with self.assertRaises(ValueError):
            bot.get_cryptogamma("BTC")

    @patch("bot.sources.reference_index_price", return_value=100)
    @patch("bot.requests.get")
    def test_reject_wrong_price_even_with_fresh_timestamp(self, get, reference):
        get.return_value.json.return_value = {
            "metrics": {"netGamma": 2},
            "squeezeLevels": {"currentPrice": 46},
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        }
        with self.assertRaisesRegex(ValueError, "differs"):
            bot.get_cryptogamma("BTC")
        get.return_value.json.return_value["squeezeLevels"]["currentPrice"] = 101
        reference.side_effect = requests.Timeout()
        with self.assertRaises(requests.Timeout):
            bot.get_cryptogamma("BTC")

    @patch("bot.time.sleep")
    @patch("bot.requests.delete")
    @patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook?thread_id=123")
    def test_delete_retry_and_404_codes(self, delete, sleep):
        rate = Mock(status_code=429)
        rate.json.return_value = {"retry_after": 0.1}
        ok = Mock(status_code=204)
        delete.side_effect = [rate, ok]
        self.assertTrue(bot.delete_message("123"))
        self.assertIn("thread_id=123", delete.call_args.args[0])
        sleep.assert_called_once_with(0.1)
        response = Mock(status_code=404)
        delete.side_effect = None
        delete.return_value = response
        response.json.return_value = {"code": 10015}
        self.assertFalse(bot.delete_message("123"))
        response.json.return_value = {"code": 10008}
        self.assertTrue(bot.delete_message("123"))

    def test_empty_fallback_gamma_rejected(self):
        with self.assertRaises(ValueError):
            sources.estimate("BTC", "Test", [(100.0, "C", 2.0, 0.0, 100.0)])

    def test_conclusions_and_gamma_levels(self):
        rows = [
            (90.0, "P", 10.0, 0.01, 100.0, "2030-12-30", 50.0),
            (95.0, "P", 2.0, 0.01, 100.0, "2030-12-30", 60.0),
            (105.0, "C", 20.0, 0.01, 100.0, "2030-12-30", 55.0),
            (110.0, "C", 3.0, 0.01, 100.0, "2030-12-30", 50.0),
        ]
        data = sources.estimate("BTC", "Deribit", rows)
        self.assertEqual(bot.gamma_concentrations(data), (90.0, 105.0))
        self.assertEqual(data["volatilityData"]["ivStrike"], 95.0)
        self.assertEqual(data["volatilityData"]["impliedVol"], "60.000000%")
        data["volatilityData"]["realizedVol"] = "40%"
        msg = bot.build_message("BTC", data)
        self.assertIn("INTERPRETATION", msg)
        self.assertIn("dampen moves", msg)
        self.assertIn("$90", msg)
        self.assertIn("$105", msg)
        self.assertIn("+20.0 percentage points", msg)
        self.assertIn("Actual dealer positioning is unknown", msg)
        self.assertNotIn("Breakout: N/A", msg)
        self.assertLess(len(msg) + 400, 2000)
        negative = sources.estimate("BTC", "Test", [(90.0, "P", 10.0, 0.01, 100.0)])
        self.assertIn("amplify moves", bot.build_message("BTC", negative))
        self.assertEqual(bot.gamma_concentrations(negative), (90.0, None))
        self.assertIn("N/A", bot.build_message("BTC", negative))

    def test_nearest_expiry_iv_converts_units(self):
        with patch("sources.get_json") as get:
            get.return_value = {
                "retCode": 0,
                "result": {
                    "list": [
                        {
                            "symbol": "BTC-30DEC30-100-C",
                            "indexPrice": "100",
                            "gamma": ".01",
                            "openInterest": "2",
                            "markIv": ".7567",
                        },
                        {
                            "symbol": "BTC-30DEC30-100-P",
                            "indexPrice": "100",
                            "gamma": ".01",
                            "openInterest": "1",
                            "markIv": ".6067",
                        },
                    ]
                },
            }
            data = sources.bybit("BTC")
            self.assertEqual(data["volatilityData"]["impliedVol"], "70.670000%")

    @patch("sources.get_json")
    def test_realized_volatility_validates_hourly_window(self, get):
        now = datetime(2030, 1, 8, tzinfo=timezone.utc)
        end = int(now.timestamp() * 1000)
        points = [
            [end - (168 - i) * 3600000, 100 * math.exp(0.001 * i + 0.01 * (i % 2))]
            for i in range(169)
        ]
        get.return_value = {"result": points}
        expected = (
            __import__("statistics").stdev(
                [math.log(b[1] / a[1]) for a, b in zip(points, points[1:])]
            )
            * math.sqrt(365 * 24)
            * 100
        )
        self.assertAlmostEqual(sources.realized_volatility_7d("BTC", now), expected)
        get.return_value = {"result": points[20:]}
        with self.assertRaises(ValueError):
            sources.realized_volatility_7d("BTC", now)
        get.return_value = {"result": points[:30] + points[31:]}
        with self.assertRaises(ValueError):
            sources.realized_volatility_7d("BTC", now)

    @patch("bot.sources.realized_volatility_7d", side_effect=requests.Timeout())
    @patch("bot.sources.deribit")
    @patch("bot.API_TOKEN", "")
    def test_rv_failure_preserves_fallback(self, deribit, rv):
        deribit.return_value = sources.estimate("BTC", "Deribit", [(100.0, "C", 2.0, 0.01, 100.0)])
        data = bot.get_gamma_data("BTC")
        self.assertNotIn("realizedVol", data["volatilityData"])
        self.assertIn("7D RV (Deribit index): **N/A**", bot.build_message("BTC", data))

    @patch("sources.get_json")
    def test_bybit(self, get):
        get.return_value = {
            "retCode": 0,
            "result": {
                "list": [
                    {
                        "symbol": "BTC-30DEC30-100-C",
                        "indexPrice": "100",
                        "gamma": ".01",
                        "openInterest": "2",
                    }
                ]
            },
        }
        self.assertEqual(sources.bybit("BTC")["metrics"]["netGamma"], 2.0)
        get.return_value = {"retCode": 10001, "retMsg": "bad"}
        with self.assertRaises(ValueError):
            sources.bybit("BTC")

    @patch("sources.get_json")
    def test_deribit(self, get):
        expiry = int(datetime(2030, 12, 30, 8, tzinfo=timezone.utc).timestamp() * 1000)
        metadata = {
            "instrument_name": "BTC-30DEC30-100-C",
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
            {"result": [metadata]},
            {"result": {"index_price": 100}},
            {
                "result": [
                    {
                        "instrument_name": metadata["instrument_name"],
                        "underlying_price": 100,
                        "open_interest": 2,
                        "mark_iv": 50,
                    }
                ]
            },
        ]
        self.assertGreater(sources.deribit("BTC")["metrics"]["netGamma"], 0)

    @patch("bot.sources.bybit")
    @patch("bot.sources.deribit")
    @patch("bot.get_cryptogamma")
    @patch("bot.API_TOKEN", "token")
    def test_fallback(self, cg, deribit, bybit):
        cg.side_effect = requests.HTTPError("401")
        deribit.side_effect = ValueError("no data")
        bybit.return_value = sources.estimate("BTC", "Bybit", [(100.0, "C", 2.0, 0.01, 100.0)])
        with (
            patch.object(bot.sources, "realized_volatility_7d", return_value=50),
            patch.dict(os.environ, {"ALLOW_UNVERIFIED_BYBIT": "1"}),
        ):
            self.assertEqual(bot.get_gamma_data("BTC")["source"], "Bybit")
        cg.assert_not_called()

    @patch("bot.sources.realized_volatility_7d", return_value=50)
    @patch("bot.sources.bybit")
    @patch("bot.sources.deribit")
    @patch("bot.get_cryptogamma")
    @patch("bot.API_TOKEN", "token")
    def test_primary_strike_source_and_consistent_data(self, cg, deribit, bybit, rv):
        data = sources.estimate(
            "BTC",
            "Deribit",
            [
                (90.0, "P", 1.0, 0.01, 100.0, "2030-12-30"),
                (110.0, "C", 2.0, 0.01, 100.0, "2030-12-30"),
            ],
        )
        deribit.return_value = data
        result = bot.get_gamma_data("BTC")
        self.assertIs(result, data)
        self.assertIs(bot.get_3d_data("BTC", data), data)
        self.assertIn("Deribit", bot.build_message("BTC", data))
        self.assertIn("$90", bot.build_message("BTC", data))
        cg.assert_not_called()
        bybit.assert_not_called()

    @patch("bot.sources.bybit")
    @patch("bot.sources.deribit")
    def test_unusable_chain_does_not_fall_back_to_aggregate(self, deribit, bybit):
        deribit.return_value = {"source": "Deribit", "profile": []}
        bybit.side_effect = requests.Timeout()
        with self.assertRaises(RuntimeError):
            bot.get_gamma_data("BTC")
        with self.assertRaises(ValueError):
            bot.create_chart("BTC", {"metrics": {"netGamma": 1}}, "unused.png")

    def test_chart_includes_watch_levels_when_net_concentration_is_small(self):
        rows = [(strike, "C", 100.0, 0.01, 100.0) for strike in range(101, 116)]
        rows.append((90.0, "P", 1.0, 0.01, 100.0))
        data = sources.estimate("BTC", "Test", rows)
        selected = bot.select_chart_strikes(data)
        self.assertEqual(len(selected), 12)
        self.assertIn(90, [row["strike"] for row in selected])
        self.assertIn(101, [row["strike"] for row in selected])

    def test_no_cross_venue_3d(self):
        with (
            patch.object(bot.sources, "bybit") as bybit,
            patch.object(bot.sources, "deribit") as deribit,
        ):
            self.assertIsNone(bot.get_3d_data("BTC", {"profile": [1]}))
            bybit.assert_not_called()
            deribit.assert_not_called()

    def test_main_keeps_old_messages_when_all_chains_fail(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(bot, "MESSAGE_FILE", os.path.join(d, "ids.json")),
            patch.object(bot, "ASSETS", ["BTC"]),
            patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(bot, "get_gamma_data", side_effect=RuntimeError("unavailable")),
            patch.object(bot, "send_discord") as send,
            patch.object(bot, "delete_message") as delete,
        ):
            bot.save_message_ids({"BTC": "old"})
            with self.assertRaises(SystemExit):
                bot.main()
            self.assertEqual(bot.load_old_messages()["BTC"], "old")
            send.assert_not_called()
            delete.assert_not_called()

    def test_chart_and_message(self):
        data = sources.estimate("BTC", "Bybit", [(100.0, "C", 2.0, 0.01, 100.0)])
        with tempfile.TemporaryDirectory() as d:
            path = bot.create_chart("BTC", data, os.path.join(d, "chart.png"))
            with open(path, "rb") as image:
                self.assertEqual(image.read(8), b"\x89PNG\r\n\x1a\n")
        self.assertIn("Actual dealer positioning is unknown", bot.build_message("BTC", data))
        self.assertIn("Bybit", bot.build_message("BTC", data))

    def test_partial_failure_preserves_old_and_saves_new(self):
        data = sources.estimate("BTC", "Bybit", [(100.0, "C", 2.0, 0.01, 100.0)])
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(bot, "MESSAGE_FILE", os.path.join(d, "ids.json")),
            patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(bot, "get_gamma_data", side_effect=[data, RuntimeError("failure")]),
            patch.object(bot, "get_3d_data", return_value=None),
            patch.object(bot, "send_discord", return_value="newbtc"),
            patch.object(bot, "delete_message", return_value=False),
        ):
            bot.save_message_ids({"BTC": "oldbtc", "ETH": "oldeth"})
            with self.assertRaises(SystemExit):
                bot.main()
            state = bot.load_old_messages()
            self.assertEqual(state["BTC"], "newbtc")
            self.assertEqual(state["ETH"], "oldeth")
            self.assertEqual(state["pending"], ["oldbtc"])

    def test_3d_aggregation_and_image(self):
        data = sources.estimate(
            "BTC",
            "Test",
            [
                (100.0, "C", 2.0, 0.01, 100.0, "2030-12-30"),
                (100.0, "P", 1.0, 0.01, 100.0, "2030-12-30"),
                (110.0, "C", 3.0, 0.01, 100.0, "2031-01-01"),
            ],
        )
        self.assertEqual(data["expiry_profile"][0]["call"] + data["expiry_profile"][0]["put"], 1.0)
        with tempfile.TemporaryDirectory() as d:
            path = bot.create_3d_chart("BTC", data, os.path.join(d, "3d.png"))
            with open(path, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
        with self.assertRaises(ValueError):
            bot.create_3d_chart("BTC", {}, "unused.png")

    def test_interactive_html(self):
        data = sources.estimate(
            "BTC",
            "Test",
            [
                (100.0, "C", 2.0, 0.01, 100.0, "2030-12-30"),
                (110.0, "P", 1.0, 0.01, 100.0, "2031-01-01"),
            ],
        )
        with tempfile.TemporaryDirectory() as d:
            path = bot.create_interactive_3d("BTC", data, os.path.join(d, "3d.html"))
            with open(path, encoding="utf8") as f:
                html = f.read()
            self.assertIn("plotly.js", html.lower())
            self.assertIn("2030-12-30", html)
            self.assertIn("GAMMA SURFACE", html)
            self.assertIn("scatter3d", html)
            self.assertLess(os.path.getsize(path), 10 * 1024 * 1024)
        with self.assertRaises(ValueError):
            bot.create_interactive_3d("BTC", {}, "unused.html")

    def test_surface_grid_no_extrapolation_and_html_surface(self):
        rows = [
            (100.0, "C", 2.0, 0.01, 100.0, "2030-12-30"),
            (120.0, "P", 2.0, 0.01, 100.0, "2030-12-30"),
            (110.0, "C", 2.0, 0.01, 100.0, "2031-01-01"),
            (120.0, "P", 1.0, 0.01, 100.0, "2031-01-01"),
        ]
        data = sources.estimate("BTC", "Test", rows)
        strikes, expiries, grid = bot.surface_grid(data)
        self.assertEqual(list(strikes), [100, 110, 120])
        self.assertTrue(__import__("math").isnan(grid[1][0]))
        self.assertAlmostEqual(grid[0][1], 0)
        with tempfile.TemporaryDirectory() as d:
            path = bot.create_interactive_3d("BTC", data, os.path.join(d, "3d.html"))
            with open(path, encoding="utf8") as f:
                html = f.read()
            self.assertIn('"type":"surface"', html)
            self.assertIn("2031-01-01", html)

    def test_pages_complete_and_incomplete(self):
        data = sources.estimate("BTC", "Test", [(100.0, "C", 2.0, 0.01, 100.0, "2030-12-30")])
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, {"PAGES_OUTPUT_DIR": os.path.join(d, "site")}),
            patch.object(bot, "MESSAGE_FILE", os.path.join(d, "ids.json")),
            patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(bot, "get_gamma_data", return_value=data),
            patch.object(bot, "send_discord", return_value="new"),
            patch.object(bot, "delete_message", return_value=True),
        ):
            bot.main()
            self.assertTrue(os.path.isfile(os.path.join(d, "site", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(d, "site", "btc.html")))
            self.assertTrue(os.path.isfile(os.path.join(d, "site", "eth.html")))
            with (
                patch.object(bot, "get_3d_data", side_effect=[data, None]),
                patch.object(
                    bot, "snapshot_fingerprint", side_effect=["changed-btc", "changed-eth"]
                ),
            ):
                bot.main()
            self.assertFalse(os.path.exists(os.path.join(d, "site", "index.html")))
            self.assertFalse(os.path.exists(os.path.join(d, "site", "eth.html")))

    def test_main_sends_two_images_and_html(self):
        data = sources.estimate("BTC", "Test", [(100.0, "C", 2.0, 0.01, 100.0, "2030-12-30")])
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(bot, "MESSAGE_FILE", os.path.join(d, "ids.json")),
            patch.object(bot, "ASSETS", ["BTC"]),
            patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(bot, "get_gamma_data", return_value=data),
            patch.object(bot, "send_discord", return_value="new") as send,
        ):
            bot.main()
            attachments = send.call_args.args[2]
            self.assertEqual(len(attachments), 3)
            self.assertTrue(attachments[0].endswith("_gamma.png"))
            self.assertTrue(attachments[1].endswith("_gamma_3d.png"))
            self.assertTrue(attachments[2].endswith("_gamma_3d_interaktif.html"))

    @patch("bot.requests.post")
    @patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook")
    def test_html_content_type(self, post):
        post.return_value.json.return_value = {"id": "1"}
        with tempfile.NamedTemporaryFile(suffix=".html") as html:
            bot.send_discord("BTC", "hello", [html.name])
        self.assertEqual(post.call_args.kwargs["files"]["files[0]"][2], "text/html")

    @patch("bot.requests.post")
    @patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook")
    def test_two_attachments(self, post):
        post.return_value.json.return_value = {"id": "1"}
        with tempfile.NamedTemporaryFile() as a, tempfile.NamedTemporaryFile() as b:
            bot.send_discord("BTC", "hello", [a.name, b.name])
        self.assertEqual(set(post.call_args.kwargs["files"]), {"files[0]", "files[1]"})

    @patch("bot.requests.post")
    @patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook?thread_id=123")
    def test_webhook_query(self, post):
        post.return_value.json.return_value = {"id": "1"}
        with tempfile.NamedTemporaryFile() as f:
            bot.send_discord("BTC", "hello", f.name)
        url = post.call_args.args[0]
        self.assertIn("thread_id=123", url)
        self.assertIn("wait=true", url)


if __name__ == "__main__":
    unittest.main()
