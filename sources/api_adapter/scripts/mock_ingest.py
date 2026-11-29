"""Manual check without hitting DMI: parses the mock forecast and submits one
complete refresh to Siddhi. Usage (from sources/api_adapter):

    python scripts/mock_ingest.py                      # just print the forecasts
    python scripts/mock_ingest.py http://localhost:7077/forecast-refreshes
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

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
    cli = argparse.ArgumentParser(description="Send mock forecast or observation data.")
    cli.add_argument("forecast_url", nargs="?", help="Siddhi forecast refresh endpoint")
    cli.add_argument("--observations", help="Comma-separated observation values in cm")
    cli.add_argument("--interval", type=float, default=1, help="Seconds between observations")
    cli.add_argument("--station", default="30336", help="DMI station ID")
    cli.add_argument("--observation-url", default="http://localhost:7076/water-level-observations")
    cli.add_argument("--cases-url", default="http://localhost:5001/dcr/cases")
    cli.add_argument("--scenario", choices=("approve", "reject"), help="Run an automatic DCR demo")
    args = cli.parse_args()
    if args.scenario:
        if args.observations:
            cli.error("--scenario and --observations cannot be combined")
        if args.interval < 0:
            cli.error("--interval must be non-negative")
        forwarder = WaterLevelObservationForwarder(observation_sink_url=args.observation_url)
        cases_url = args.cases_url
        response = requests.get(cases_url, timeout=30)
        response.raise_for_status()
        existing_cases = {case["id"] for case in response.json()}
        values = (150.0, 149.0, 148.0, 147.0 if args.scenario == "approve" else 1500.0, 140.0, 130.0)
        case_id = None
        for index, value in enumerate(values):
            event = WaterLevelObservation(
                station_id=args.station, observed_at=datetime.now(timezone.utc).isoformat(),
                sea_level_cm=value,
            ).to_event()
            forwarder.send_observation(event)
            print(f"Submitted {args.scenario} observation station={args.station} value_cm={value}", flush=True)
            expected = {0: "A3", 2: "A4", 3: "A45" if args.scenario == "approve" else "A11", 5: "finished"}.get(index)
            if expected:
                deadline = time.monotonic() + 300
                while time.monotonic() < deadline:
                    response = requests.get(cases_url, timeout=30)
                    response.raise_for_status()
                    cases = [
                        case for case in response.json()
                        if case["station"] == args.station
                        and case["id"] not in existing_cases
                        and (case_id is None or case["id"] == case_id)
                    ]
                    if cases:
                        case = cases[-1]
                        case_id = case["id"]
                        if expected in case["history"] or (expected == "finished" and case["status"] == "finished"):
                            print(f"Confirmed {expected} case_id={case_id} simulation={case['simulation']}", flush=True)
                            break
                    time.sleep(1)
                else:
                    raise TimeoutError(f"DCR case {case_id or args.station} did not reach {expected}")
            if index < len(values) - 1:
                time.sleep(args.interval)
        return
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
        forwarder = PreparednessDecisionForwarder(decision_sink_url=args.forecast_url)
        forwarder.send_forecast_refresh("copenhagen", forecasts)
        print(f"Submitted {len(forecasts)} forecasts to {args.forecast_url}")
    else:
        print(f"{len(forecasts)} forecasts parsed")


if __name__ == "__main__":
    main()
