import copy
import os
import tempfile
import unittest
from unittest.mock import patch

import bot
import sources


class ReportFormatTests(unittest.TestCase):
    def sample(self, asset):
        price = 50000.0 if asset == "BTC" else 2500.0
        rows = [
            (price * 0.9, "P", 2.0, 0.0001, price, "2030-12-30", 70.0),
            (price * 1.1, "C", 3.0, 0.0001, price, "2030-12-30", 70.0),
        ]
        data = sources.estimate(asset, "Deribit", rows)
        data.update(price_type="Deribit index", observedAt="2026-12-01T03:20:00+00:00")
        data["coverage"]["active"] = 3
        data["volatilityData"]["realizedVol"] = "47.7%"
        return data

    def test_both_assets_values_and_sections(self):
        headings = [
            "MARKET",
            "GEX BREAKDOWN",
            "KEY GAMMA LEVELS",
            "VOLATILITY",
            "INTERPRETATION",
            "DATA QUALITY: DEGRADED",
        ]
        for asset in ("BTC", "ETH"):
            data = self.sample(asset)
            original = copy.deepcopy(data)
            report = bot.build_message(asset, data)
            self.assertEqual(data, original)
            self.assertEqual(
                sorted(report.index("**" + h + "**") for h in headings),
                [report.index("**" + h + "**") for h in headings],
            )
            self.assertIn(bot._format_price(data["squeezeLevels"]["currentPrice"]), report)
            for k in ("netGamma", "callGamma", "putGamma"):
                self.assertIn(bot._format_signed_currency(data["metrics"][k]), report)
            self.assertIn(
                bot._format_signed_currency(data["metrics"]["grossGamma"]).lstrip("+"), report
            )
            self.assertIn(bot._format_ratio(data["metrics"]["putCallRatio"]), report)
            for value in bot.gamma_concentrations(data):
                self.assertIn(bot._format_price(value), report)
            self.assertIn("70.0%", report)
            self.assertIn("47.7%", report)
            self.assertIn("+22.3 percentage points", report)
            self.assertIn("2 / 3 active instruments used • 1 expiry", report)
            self.assertIn("8-hour reporting delay", report)
            self.assertIn("Field observation times unavailable", report)
            self.assertIn("OI observation time unavailable", report)
            self.assertEqual(report.count("Retrieved"), 1)
            self.assertEqual(report.count("Actual dealer positioning is unknown"), 1)
            self.assertLess(
                len(
                    (
                        report + "\n`3D GEX chart: btc_gamma_3d_interaktif.html (HTML attachment)`"
                    ).encode("utf-16-le")
                )
                // 2,
                2000,
            )

    def test_quality_status_missing_data_and_time(self):
        for status in ("HEALTHY", "DEGRADED", "STALE", "INVALID"):
            data = self.sample("BTC")
            data["quality"]["status"] = status
            data.pop("observedAt")
            data["metrics"]["netGamma"] = None
            data["volatilityData"] = {}
            msg = bot.build_message("BTC", data)
            self.assertIn("DATA QUALITY: " + status, msg)
            self.assertIn("Retrieval time unavailable", msg)
            self.assertIn("Net GEX: **N/A / 1%**", msg)
            self.assertIn("ATM IV: **N/A**", msg)
            self.assertIn("no model interpretation", msg)
        data["observedAt"] = "bad-time"
        self.assertIn("Retrieval time unavailable", bot.build_message("BTC", data))

    def test_length_rejected_without_truncating_or_posting(self):
        with patch("bot.requests.post") as post:
            with self.assertRaisesRegex(ValueError, "2000"):
                bot.send_discord("BTC", "a" * 2001, [])
            post.assert_not_called()

    def test_discord_still_sends_html_attachment(self):
        data = self.sample("BTC")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(bot, "DISCORD_WEBHOOK_URL", "https://example.com/webhook"),
            patch("bot.requests.post") as post,
        ):
            path = bot.create_interactive_3d("BTC", data, os.path.join(directory, "btc.html"))
            post.return_value.json.return_value = {"id": "123"}
            bot.send_discord(
                "BTC",
                bot.build_message("BTC", data) + "\n`3D GEX chart: btc.html (HTML attachment)`",
                [path],
            )
            attachment = post.call_args.kwargs["files"]["files[0]"]
            self.assertEqual(attachment[0], "btc.html")
            self.assertEqual(attachment[2], "text/html")


if __name__ == "__main__":
    unittest.main()
