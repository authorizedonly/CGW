"""Public-data, no-Discord verification of the bounded scenario snapshot."""

import json
import os
import sys
import tempfile

import bot
import gamma_profile
import sources
import synchronized_snapshot


def main():
    output, failed = [], False
    for asset in ("BTC", "ETH"):
        try:
            before = sources.deribit(asset)
            data = synchronized_snapshot.acquire(asset, before)
            scenario = gamma_profile.calculate(data, asset)
            data["gamma_scenario"] = scenario
            with tempfile.TemporaryDirectory() as directory:
                png = bot.create_chart(asset, data, os.path.join(directory, "strike.png"))
                report = bot.build_message(asset, data)
                files = {"strike_png_bytes": os.path.getsize(png), "report_chars": len(report)}
                if scenario["reliable"]:
                    p = bot.create_scenario_chart(
                        asset, data, scenario, os.path.join(directory, "scenario.png")
                    )
                    h = bot.create_scenario_chart(
                        asset, data, scenario, os.path.join(directory, "scenario.html"), True
                    )
                    files.update(
                        profile_png_bytes=os.path.getsize(p), profile_html_bytes=os.path.getsize(h)
                    )
            output.append(
                {
                    "asset": asset,
                    "retrieved_at": data["observedAt"],
                    "quality": data["quality"],
                    "coverage": data["coverage"],
                    "metrics": data["metrics"],
                    "spot": scenario["spot"],
                    "regime": scenario["regime"],
                    "reliable": scenario["reliable"],
                    "stability_checked": scenario["stability_checked"],
                    "stability_passed": scenario["stability_passed"],
                    "range": scenario["range"],
                    "roots": scenario["roots"] if scenario["reliable"] else [],
                    "report": report,
                    "files": files,
                }
            )
            if not scenario["reliable"]:
                failed = True
        except Exception as exc:
            failed = True
            output.append({"asset": asset, "error": type(exc).__name__, "detail": str(exc)[:350]})
    print(json.dumps(output, indent=2, allow_nan=False))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
