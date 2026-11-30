"""Manual check without hitting DMI: parses a mock forecast and submits it to Siddhi.
Usage (from sources/api_adapter):

    python scripts/mock_ingest.py                      # just print the forecasts
    python scripts/mock_ingest.py http://localhost:7077/forecast-refreshes
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dmi import DMIParser  # noqa: E402
from service import (  # noqa: E402
    PreparednessDecisionForwarder,
    WaterLevelObservationForwarder,
)

from models import WaterLevelObservation  # noqa: E402

MOCK = ROOT / "tests" / "mock_data"


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Send mock forecast or observation data to Siddhi."
    )
    cli.add_argument("forecast_url", nargs="?", help="Siddhi forecast refresh endpoint")
    cli.add_argument("--observations", help="Comma-separated observation values in cm")
    cli.add_argument("--interval", type=float, default=1, help="Seconds between observations")
    cli.add_argument("--station", default="30336", help="DMI station ID")
    cli.add_argument(
        "--observation-url",
        default="http://localhost:7076/water-level-observations",
    )
    args = cli.parse_args()
    if args.observations:
        if args.interval < 0:
            cli.error("--interval must be non-negative")
        try:
            values = [float(value) for value in args.observations.split(",")]
        except ValueError:
            cli.error("--observations must contain comma-separated numbers")
        forwarder = WaterLevelObservationForwarder(observation_sink_url=args.observation_url)
        for index, value in enumerate(values):
            event = WaterLevelObservation(
                station_id=args.station,
                observed_at=datetime.now(timezone.utc).isoformat(),
                sea_level_cm=value,
                source_system="mock.manual",
            ).to_event()
            forwarder.send_observation(event)
            print(f"Submitted observation station={args.station} value_cm={value}", flush=True)
            if index < len(values) - 1:
                time.sleep(args.interval)
        return
    parser = DMIParser()
    raw = json.loads((MOCK / "forecast_edr.json").read_text())
    issued = parser.parse_time(raw["domain"]["axes"]["t"]["values"][0])
    forecasts = [
        forecast.to_event()
        for forecast in parser.forecast(raw, "copenhagen", issued_at=issued)
    ]

    for forecast in forecasts:
        print(json.dumps(forecast))
    if args.forecast_url:
        forwarder = PreparednessDecisionForwarder(
            decision_sink_url=args.forecast_url,
            origin="simulation",
        )
        forwarder.send_forecast_refresh("copenhagen", forecasts)
        print(f"Submitted {len(forecasts)} forecasts to {args.forecast_url}")
    else:
        print(f"{len(forecasts)} forecasts parsed")


if __name__ == "__main__":
    main()
