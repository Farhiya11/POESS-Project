"""Replay recorded DCR events in disposable simulations of a selected graph."""

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import requests

from .engine import ConformanceInputError, _parse_timestamp, _sha256, load_xes_traces


def available_dcr_logs(log_root: Path) -> list[str]:
    xes_root = log_root / "dcr" / "xes"
    return sorted(path.name for path in xes_root.glob("*.xes") if path.is_file())


class DcrConformanceAdapter:
    def __init__(self, log_root: Path, service_url: str) -> None:
        self._log_root = log_root
        self._service_url = service_url.rstrip("/")

    def _replay(self, trace: dict, graph_title: str) -> dict:
        recorded = [
            event for event in trace["events"]
            if event["attributes"].get("payload:executed_event_id")
            and event["name"] != "DCR Case Finished"
        ]
        events = []
        seen = {}
        for event in recorded:
            key = (event["attributes"]["payload:executed_event_id"], _parse_timestamp(event["timestamp"]))
            if key in seen:
                if seen[key] != event["attributes"]:
                    return {
                        "case_id": trace["case_id"], "status": "not_evaluated", "activities": [],
                        "reason": "Conflicting records share an event ID and timestamp.",
                    }
                continue
            seen[key] = event["attributes"]
            events.append(event)
        result = {
            "case_id": trace["case_id"], "status": "not_evaluated",
            "activities": [event["attributes"]["payload:executed_event_id"] for event in events],
            "activity_details": [
                {"id": event["attributes"]["payload:executed_event_id"], "name": event["name"]}
                for event in events
            ],
            "duplicate_records": len(recorded) - len(events),
        }
        names = {event["name"] for event in trace["events"]}
        if not events or "DCR Case Started" not in names or "DCR Case Finished" not in names:
            result["reason"] = "Missing case start, finish, or executed event IDs; trace may be incomplete."
            return result
        timestamps = [_parse_timestamp(event["timestamp"]) for event in events]
        if len(set(timestamps)) != len(timestamps):
            result["reason"] = "Executed events have identical timestamps; their order is ambiguous."
            return result

        name = f"conformance-replay-{uuid4().hex}"
        url = f"{self._service_url}/simulations"
        try:
            response = requests.post(url, json={
                "graph_title": graph_title, "simulation_title": name,
                "reference_name": name,
            }, timeout=30)
            response.raise_for_status()
            simulation = response.json()["name"]
            if simulation != name:
                raise ConformanceInputError(f"Unexpected replay simulation name {simulation!r}; inspect DCR simulations.")
        except (requests.RequestException, ValueError, KeyError) as error:
            raise ConformanceInputError(
                f"Could not create replay {name}. Check the DCR service and whether the simulation was created: {error}"
            ) from error

        simulation_url = f"{url}/{quote(name, safe='')}"
        try:
            for event_id in result["activities"]:
                response = requests.get(f"{simulation_url}/events/available", timeout=30)
                response.raise_for_status()
                items = response.json()
                if not isinstance(items, list) or not all(
                    isinstance(item, dict) and isinstance(item.get("event"), dict)
                    and isinstance(item["event"].get("id"), str) for item in items
                ):
                    raise ValueError("Invalid available-events response")
                available = {item["event"]["id"] for item in items}
                if event_id not in available:
                    result.update(status="non_conformant", reason=f"Event {event_id} is not enabled.", enabled_events=sorted(available))
                    return result
                response = requests.post(
                    f"{simulation_url}/events", json={"event_ids": [event_id]}, timeout=30,
                )
                response.raise_for_status()
            response = requests.get(simulation_url, timeout=30)
            response.raise_for_status()
            status = response.json().get("status")
            if status not in ("running", "finished"):
                raise ValueError("Invalid DCR simulation status")
            result["status"] = "conformant" if status == "finished" else "incomplete"
            if status != "finished":
                result["reason"] = "The replay has remaining included pending events."
            return result
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            raise ConformanceInputError(f"Replay failed for case {trace['case_id']!r}: {error}") from error
        finally:
            try:
                cleanup = requests.delete(simulation_url, timeout=30)
                cleanup.raise_for_status()
            except requests.RequestException as error:
                raise ConformanceInputError(
                    f"Could not delete replay {name}; remove it manually using the DCR service: {error}"
                ) from error

    def run(self, *, log_file: str, case_id: str = "", graph_title: str = "") -> dict:
        if Path(log_file).name != log_file or not log_file.endswith(".xes"):
            raise ConformanceInputError("Select a DCR XES file from the log list.")
        if not graph_title.strip():
            raise ConformanceInputError("Select a DCR graph title.")
        try:
            response = requests.get(f"{self._service_url}/graphs", timeout=30)
            response.raise_for_status()
            graphs = response.json()
        except (requests.RequestException, ValueError) as error:
            raise ConformanceInputError(
                f"DCR microservice is unavailable or not configured: {error}"
            ) from error
        if not isinstance(graphs, dict) or graph_title not in graphs:
            raise ConformanceInputError(f"DCR graph {graph_title!r} is not available.")
        log_path = self._log_root / "dcr" / "xes" / log_file
        if not log_path.is_file():
            raise ConformanceInputError(f"XES log {log_file!r} does not exist.")
        traces = load_xes_traces(log_path, "DCR")
        selected = [trace for trace in traces if not case_id or trace["case_id"] == case_id]
        if not selected:
            raise ConformanceInputError("No matching case was found in the selected log.")
        results = [self._replay(trace, graph_title.strip()) for trace in selected]
        counts = {status: sum(item["status"] == status for item in results) for status in (
            "conformant", "non_conformant", "incomplete", "not_evaluated",
        )}
        counts.update(
            traces_selected=len(results),
            traces_evaluated=len(results) - counts["not_evaluated"],
            traces_not_evaluated=counts["not_evaluated"],
        )
        return {
            "summary": {
                "engine": "DCR", "algorithm": "DCR graph replay",
                "source": {"xes_file": log_file, "log_sha256": _sha256(log_path), "graph_title": graph_title.strip()},
                "counts": counts, "generated_at": datetime.now(timezone.utc).isoformat(),
                "notes": [
                    "Replay uses the selected graph's current version; older traces do not identify their original graph version.",
                    "Only recorded executed event IDs are replayed; missing log events cannot be detected reliably.",
                    "Identical repeated event records are treated as logging retries.",
                    "This checks graph control flow, not water-level decisions, data values, roles, or historical timing.",
                ],
            },
            "traces": results,
        }
