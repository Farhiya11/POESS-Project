"""Request graph-independent observation decisions from Siddhi."""

import json
import math
import os

import requests

DCR_DECISION_URL = os.getenv("DCR_DECISION_URL", "http://siddhi:7078/dcr-decision")


def evaluate_observation(station, value, timestamp, lifecycle=None, idle=False):
    context = {
        "station_id": station,
        "value": value,
        "observed_at": timestamp,
        "maximum": lifecycle.maximum if lifecycle else None,
        "non_increasing_count": lifecycle.non_increasing_count if lifecycle else 0,
        "below_threshold_count": lifecycle.below_threshold_count if lifecycle else 0,
        "idle": idle,
    }
    response = requests.post(DCR_DECISION_URL, json={"context_json": json.dumps(context)}, timeout=30)
    response.raise_for_status()
    result = response.json()
    event = result.get("event") if isinstance(result, dict) else None
    if not isinstance(event, dict) or not isinstance(event.get("decision_json"), str):
        raise ValueError("Siddhi returned an invalid DCR decision")
    decision = json.loads(event["decision_json"])
    if not isinstance(decision, dict):
        raise ValueError("Siddhi returned an invalid DCR decision")
    if decision.get("error"):
        raise ValueError(f"Siddhi DCR decision failed: {decision['error']}")
    required = ("threshold", "maximum", "non_increasing_count", "below_threshold_count",
                "above_threshold", "peak", "close", "approve", "verification")
    if any(key not in decision for key in required):
        raise ValueError("Siddhi DCR decision is missing required fields")
    numbers = ("threshold", "maximum")
    counts = ("non_increasing_count", "below_threshold_count")
    flags = ("above_threshold", "peak", "close", "approve")
    if (
        any(isinstance(decision[key], bool) or not isinstance(decision[key], (int, float))
            or not math.isfinite(decision[key]) for key in numbers)
        or any(type(decision[key]) is not int or decision[key] < 0 for key in counts)
        or any(type(decision[key]) is not bool for key in flags)
        or not isinstance(decision["verification"], dict)
        or type(decision["verification"].get("passed")) is not bool
        or not isinstance(decision["verification"].get("checks"), dict)
    ):
        raise ValueError("Siddhi returned invalid DCR decision field values")
    return decision
