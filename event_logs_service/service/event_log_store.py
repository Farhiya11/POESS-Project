from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_event_payload(data):
    payload = (
        data.get("event")
        if isinstance(data, dict)
        and "event" in data
        and isinstance(data["event"], dict)
        else data
    )

    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}

    event_name = (
        payload.get("event")
        or payload.get("activity")
        or payload.get("name")
        or "unknown"
    )
    timestamp = payload.get("timestamp") or utc_now_iso()
    case_id = (
        payload.get("case_id")
        or payload.get("case")
        or payload.get("trace_id")
        or "UNKNOWN_CASE"
    )
    order_id = payload.get("order_id")
    role = payload.get("role") or payload.get("user") or payload.get("actor") or "system"
    engine = str(payload.get("process_engine") or "BPMN").strip().lower()
    if engine not in {"bpmn", "dcr"}:
        raise ValueError("process_engine must be BPMN or DCR")

    error = payload.get("error")
<<<<<<< HEAD
    event_id = payload.get("event_id")
    if event_id is not None and (
        not isinstance(event_id, str)
        or not event_id.strip()
        or len(event_id) > 256
    ):
        raise ValueError(
            "event_id must be a non-empty string of at most 256 characters"
        )
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    payload_data = payload.get("payload") or {}
    if isinstance(payload_data, str):
        try:
            payload_data = json.loads(payload_data)
        except (TypeError, ValueError):
            payload_data = {"raw": payload_data}

    standard_fields = {
        "case_id",
        "order_id",
        "event",
        "activity",
        "name",
        "timestamp",
        "role",
        "user",
        "actor",
        "error",
<<<<<<< HEAD
        "event_id",
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        "payload",
        "process_engine",
    }
    source_fields = {
        key: value
        for key, value in payload.items()
        if key not in standard_fields and value is not None
    }
    if isinstance(payload_data, dict):
        payload_data = {**source_fields, **payload_data}

    return {
        "case_id": str(case_id),
        "order_id": str(order_id) if order_id is not None else "",
        "event": str(event_name),
        "timestamp": str(timestamp),
        "role": str(role),
        "process_engine": engine,
<<<<<<< HEAD
        "event_id": event_id.strip() if event_id is not None else None,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        "error": str(error) if error is not None else "",
        "payload": payload_data,
    }


def write_json_store(events, event_store):
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=event_store.parent,
            prefix=f".{event_store.name}.",
            suffix=".tmp",
            delete=False,
        ) as event_file:
            temporary_path = Path(event_file.name)
            json.dump(events, event_file, indent=2, ensure_ascii=False)
            event_file.flush()
            os.fsync(event_file.fileno())
        os.replace(temporary_path, event_store)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def read_trace_metadata(metadata_file):
    if not metadata_file.exists():
        return {}
    with metadata_file.open("r", encoding="utf-8") as metadata_handle:
        metadata = json.load(metadata_handle)
    valid_metadata = isinstance(metadata, dict) and all(
        isinstance(case_id, str)
        and isinstance(trace, dict)
        and isinstance(trace.get("state"), str)
        and trace["state"] in {"active", "sealed"}
        and all(
            key not in trace or isinstance(trace[key], str)
            for key in (
                "outcome",
                "process_instance_key",
                "process_definition_id",
                "model_sha256",
                "opened_at",
                "completed_at",
            )
        )
        and (
            "model_sha256" not in trace
            or re.fullmatch(r"[0-9a-f]{64}", trace["model_sha256"])
        )
        for case_id, trace in metadata.items()
    )
    if not valid_metadata:
        raise ValueError(f"Invalid trace metadata in {metadata_file}")
    return metadata


def write_trace_metadata(metadata, metadata_file):
    write_json_store(metadata, metadata_file)


def read_event_store(event_store):
    if not event_store.exists():
        return []
    with event_store.open("r", encoding="utf-8") as event_file:
        events = json.load(event_file)
    if not isinstance(events, list) or not all(
        isinstance(event, dict) for event in events
    ):
        raise ValueError(f"Invalid event store in {event_store}")
    return events


<<<<<<< HEAD
def find_event_by_id(log_root, engine, event_id):
    event_directory = log_root / engine / "json"
    for event_file in sorted(event_directory.glob("*_events.json")):
        for event in read_event_store(event_file):
            if event.get("event_id") == event_id:
                return event
    return None


def same_idempotent_event(existing, candidate):
    comparable_fields = (
        "event_id",
        "case_id",
        "order_id",
        "event",
        "role",
        "process_engine",
        "error",
        "payload",
    )
    return all(
        existing.get(field) == candidate.get(field)
        for field in comparable_fields
    )


=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
def trace_data_across_runs(log_root, engine, case_id):
    trace_events = []
    trace_metadata_entries = []
    seen_events = set()
<<<<<<< HEAD
    seen_event_ids = {}
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    event_directory = log_root / engine / "json"

    for event_file in sorted(event_directory.glob("*_events.json")):
        events = read_event_store(event_file)
        for event in events:
            if event.get("case_id") != case_id:
                continue
<<<<<<< HEAD
            event_id = event.get("event_id")
            if event_id:
                existing = seen_event_ids.get(event_id)
                if existing is not None:
                    if not same_idempotent_event(existing, event):
                        raise ValueError(
                            f"Conflicting event records share event_id {event_id!r}"
                        )
                    continue
                seen_event_ids[event_id] = event
                trace_events.append(event)
                continue

=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
            fingerprint = json.dumps(
                event,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
            if fingerprint not in seen_events:
                seen_events.add(fingerprint)
                trace_events.append(event)

        metadata_file = event_file.with_name(
            event_file.name.replace("_events.json", "_traces.json")
        )
        metadata = read_trace_metadata(metadata_file)
        if case_id in metadata:
            trace_metadata_entries.append(metadata[case_id])

    return trace_events, trace_metadata_entries


def find_sealed_trace_metadata(log_root, engine, case_id, current_metadata_file):
    metadata_files = (log_root / engine / "json").glob("*_traces.json")
    for metadata_file in metadata_files:
        if metadata_file == current_metadata_file:
            continue
        metadata = read_trace_metadata(metadata_file)
        trace_metadata = metadata.get(case_id)
        if trace_metadata and trace_metadata.get("state") == "sealed":
            return trace_metadata
    return None
