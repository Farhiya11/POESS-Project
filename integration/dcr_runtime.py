"""DCR case state and microservice transport helpers."""

import json
import os
import threading
from _thread import LockType, RLock
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests
from dcr_graph import DCR_RULES

SIDDHI_CALLBACK_URL = os.getenv("DCR_SIDDHI_CALLBACK_URL", "http://siddhi:7075/middleman")
DCR_SERVICE_URL = os.getenv("DCR_SERVICE_URL", "http://microservice:5001").rstrip("/")


@dataclass
class CaseLifecycle:
    lock: RLock = field(default_factory=RLock)
    finish_emitted: bool = False
    closed: bool = False
    station_id: str | None = None
    source: str | None = None
    threshold: float | None = None
    maximum: float | None = None
    last_observed_at: datetime | None = None
    latest_value: float | None = None
    verification: dict = field(default_factory=dict)
    approved: bool = False
    closure_decision: bool = False
    non_increasing_count: int = 0
    below_threshold_count: int = 0
    event_history: list[str] = field(default_factory=list)
    event_labels: dict[str, str] = field(default_factory=dict)
    pending_command: tuple[str, str, dict] | None = None
    timer: threading.Timer | None = None

    @property
    def status(self) -> str:
        return "finished" if self.finish_emitted else "running"

    # A case finishes only after A4 has executed, its episode closes, and the graph accepts.
    def should_finish(self, accepting: bool) -> bool:
        return (
            DCR_RULES["peak"] in self.event_history and self.closed
            and accepting and not self.finish_emitted
        )


dcr_simulations: dict[str, str | None] = {}
dcr_lifecycles: dict[str, CaseLifecycle] = {}
dcr_lock = threading.RLock()
station_episodes: dict[str, str] = {}
station_last_observation: dict[str, datetime] = {}
station_locks: dict[str, LockType] = {}
dcr_starts: dict[str, threading.Event] = {}
dcr_start_errors: dict[str, dict] = {}


def normalize_dcr_payload(data: dict[str, Any]) -> dict[str, Any]:
    nested = data.get("event")
    if nested is not None and not isinstance(nested, dict):
        raise ValueError("event must be an object")
    nested = nested or {}
    result = {}
    for key in ("order_id", "event_id", "graph_title", "command_id"):
        outer = data.get(key)
        inner = nested.get(key)
        if outer not in (None, "") and inner not in (None, "") and outer != inner:
            raise ValueError(f"Conflicting {key} values")
        result[key] = outer if outer not in (None, "") else inner if inner not in (None, "") else None
    return result


def send_callback(order_id, case_id, event, payload, status, finished_transition=False):
    body = {
        "order_id": order_id, "case_id": str(case_id), "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(), "role": "dcr",
        "payload": json.dumps({**payload, "status": status}),
        "status": "finished" if finished_transition else "running", "error": "",
    }
    response = requests.post(SIDDHI_CALLBACK_URL, json=body, timeout=30)
    response.raise_for_status()


def events_url(simulation_name, suffix=""):
    return f"{DCR_SERVICE_URL}/simulations/{quote(simulation_name, safe='')}/events{suffix}"


def state_url(simulation_name):
    return f"{DCR_SERVICE_URL}/simulations/{quote(simulation_name, safe='')}/state?only_events=true"


# Engine "finished" means accepting; integration completion also requires a closed episode.
def simulation_status(simulation_name):
    response = requests.get(f"{DCR_SERVICE_URL}/simulations/{quote(simulation_name, safe='')}", timeout=30)
    response.raise_for_status()
    result = response.json()
    status = result.get("status") if isinstance(result, dict) else None
    if status not in {"running", "finished"}:
        raise ValueError("DCR response did not contain a valid simulation status")
    return status


def enabled_events(response):
    return [
        item["event"] for item in response.json()
        if isinstance(item, dict) and isinstance(item.get("event"), dict)
        and item["event"].get("enabled") is True
    ]


def upstream_status(error):
    response = getattr(error, "response", None)
    return response.status_code if response is not None else None
