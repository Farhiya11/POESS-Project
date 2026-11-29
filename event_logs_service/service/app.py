import json
import os
import re
from datetime import datetime
from pathlib import Path
from threading import Lock

from flask import Flask, jsonify, request

from event_logs_service.conformance import (
    BpmnConformanceAdapter,
    ConformanceEngine,
    register_conformance_routes,
)
from event_logs_service.compliance import register_compliance_routes
from event_log_store import (
<<<<<<< HEAD
    find_event_by_id,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    find_sealed_trace_metadata,
    normalize_event_payload,
    read_event_store,
    read_trace_metadata,
<<<<<<< HEAD
    same_idempotent_event,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    trace_data_across_runs,
    write_json_store,
    write_trace_metadata,
)
from xes_writer import build_xes

app = Flask(__name__)

LOG_ROOT = Path(os.getenv("EVENT_LOG_ROOT", "/data"))
EVENT_ENGINES = ("bpmn", "dcr")
<<<<<<< HEAD
APPLICATION_VERSION = (
    os.getenv("POESS_APPLICATION_VERSION")
    or os.getenv("EVENT_LOG_CONTAINER_VERSION", "dev")
).strip()
if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", APPLICATION_VERSION):
    raise RuntimeError("POESS_APPLICATION_VERSION must be a valid Docker image tag")
=======
CONTAINER_VERSION = os.getenv("EVENT_LOG_CONTAINER_VERSION", "dev").strip()
if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", CONTAINER_VERSION):
    raise RuntimeError("EVENT_LOG_CONTAINER_VERSION must be a valid Docker image tag")
>>>>>>> 3b72730 (Add event log service components and update project structure)

configured_bpmn_model_root = os.getenv("BPMN_MODEL_ROOT")
if configured_bpmn_model_root:
    BPMN_MODEL_ROOT = Path(configured_bpmn_model_root)
else:
    app_path = Path(__file__).resolve()
    if len(app_path.parents) > 2:
        BPMN_MODEL_ROOT = (
            app_path.parents[2] / "pais" / "bpmn" / "microservice"
        )
    else:
        BPMN_MODEL_ROOT = Path("/models/bpmn")
EVENT_STORE_LOCKS = {engine: Lock() for engine in EVENT_ENGINES}


def event_store_path(engine: str) -> Path:
<<<<<<< HEAD
    return LOG_ROOT / engine / "json" / f"{APPLICATION_VERSION}_events.json"


def xes_file_path(engine: str) -> Path:
    return LOG_ROOT / engine / "xes" / f"{APPLICATION_VERSION}_process_log.xes"


def trace_metadata_path(engine: str) -> Path:
    return LOG_ROOT / engine / "json" / f"{APPLICATION_VERSION}_traces.json"
=======
    return LOG_ROOT / engine / "json" / f"{CONTAINER_VERSION}_events.json"


def xes_file_path(engine: str) -> Path:
    return LOG_ROOT / engine / "xes" / f"{CONTAINER_VERSION}_process_log.xes"


def trace_metadata_path(engine: str) -> Path:
    return LOG_ROOT / engine / "json" / f"{CONTAINER_VERSION}_traces.json"
>>>>>>> 3b72730 (Add event log service components and update project structure)


for engine in EVENT_ENGINES:
    (LOG_ROOT / engine / "json").mkdir(parents=True, exist_ok=True)
    (LOG_ROOT / engine / "xes").mkdir(parents=True, exist_ok=True)

conformance_engine = ConformanceEngine(LOG_ROOT / "reports")
conformance_engine.register(
    "bpmn",
    BpmnConformanceAdapter(LOG_ROOT, BPMN_MODEL_ROOT),
)
register_conformance_routes(
    app,
    log_root=LOG_ROOT,
    bpmn_model_root=BPMN_MODEL_ROOT,
    engine=conformance_engine,
)
register_compliance_routes(app, log_root=LOG_ROOT)


@app.route("/log", methods=["POST"])
def log_event():
    data = request.get_json(silent=True) or {}
    if not data:
        return jsonify({"status": "invalid", "message": "No JSON payload received"}), 400

    try:
        event = normalize_event_payload(data)
    except ValueError as error:
        return jsonify({"status": "invalid", "message": str(error)}), 400

    engine = event["process_engine"]
    event_store = event_store_path(engine)
    xes_file = xes_file_path(engine)
    metadata_file = trace_metadata_path(engine)

    with EVENT_STORE_LOCKS[engine]:
        try:
            events = read_event_store(event_store)
            metadata = read_trace_metadata(metadata_file)
<<<<<<< HEAD
            existing_event = (
                find_event_by_id(LOG_ROOT, engine, event["event_id"])
                if event["event_id"] is not None
                else None
            )
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        except (json.JSONDecodeError, OSError, ValueError):
            app.logger.exception(
                "Unable to read event or trace metadata for engine %s", engine
            )
            return jsonify(
                {"status": "error", "message": "Stored event log is unavailable"}
            ), 500

<<<<<<< HEAD
        if existing_event is not None:
            if same_idempotent_event(existing_event, event):
                return jsonify(
                    {
                        "status": "duplicate",
                        "process_engine": engine.upper(),
                        "case_id": event["case_id"],
                        "event_id": event["event_id"],
                    }
                ), 200
            return jsonify(
                {
                    "status": "conflict",
                    "message": "event_id already identifies a different event",
                    "event_id": event["event_id"],
                }
            ), 409

=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        case_id = event["case_id"]
        if case_id not in metadata:
            try:
                previous_seal = find_sealed_trace_metadata(
                    LOG_ROOT, engine, case_id, metadata_file
                )
            except (json.JSONDecodeError, OSError, ValueError):
                app.logger.exception(
                    "Unable to check prior trace state for case %s", case_id
                )
                return jsonify(
                    {"status": "error", "message": "Trace state is unavailable"}
                ), 500
            if previous_seal is not None:
                app.logger.warning(
                    "Rejected late event %s for previously sealed trace %s",
                    event["event"],
                    case_id,
                )
                return jsonify(
                    {
                        "status": "sealed",
                        "message": "Events cannot be appended to a sealed trace",
                        "case_id": case_id,
                    }
                ), 409
        trace_metadata = metadata.setdefault(
            case_id,
            {"state": "active", "opened_at": event["timestamp"]},
        )
        if trace_metadata.get("state") == "sealed":
            app.logger.warning(
                "Rejected late event %s for sealed trace %s", event["event"], case_id
            )
            return jsonify(
                {
                    "status": "sealed",
                    "message": "Events cannot be appended to a sealed trace",
                    "case_id": case_id,
                }
            ), 409
        payload = event.get("payload")
        if isinstance(payload, dict):
            for source, target in (
                ("process_instance_key", "process_instance_key"),
                ("process_definition_id", "process_definition_id"),
                ("model_sha256", "model_sha256"),
            ):
                if payload.get(source) is not None:
                    value = str(payload[source])
                    recorded_value = trace_metadata.get(target)
                    if recorded_value is not None and recorded_value != value:
                        return jsonify(
                            {
                                "status": "invalid",
                                "message": f"Trace metadata {target!r} cannot change",
                                "case_id": case_id,
                            }
                        ), 409
                    trace_metadata[target] = value
        events.append(event)
        try:
            write_json_store(events, event_store)
            write_trace_metadata(metadata, metadata_file)
            build_xes(events, xes_file, metadata)
        except (OSError, TypeError, ValueError):
            app.logger.exception(
                "Unable to persist event %s for case %s",
                event["event"],
                case_id,
            )
            return jsonify(
                {"status": "error", "message": "Event could not be persisted"}
            ), 500

    print(
        f"[XES] Logged engine={engine} event={event['event']} "
        f"case_id={event['case_id']} ts={event['timestamp']}",
        flush=True,
    )
    return jsonify(
        {
            "status": "logged",
            "process_engine": engine.upper(),
            "json_file": str(event_store),
            "xes_file": str(xes_file),
        }
    ), 200


@app.post("/traces/<engine>/<case_id>/seal")
def seal_trace(engine, case_id):
    if engine != "bpmn":
        return jsonify({"error": "Only BPMN traces can be sealed."}), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON trace completion metadata is required."}), 400

    process_instance_key = data.get("process_instance_key")
    process_definition_id = data.get("process_definition_id")
    model_sha256 = data.get("model_sha256")
    process_state = str(data.get("process_state", "")).upper()
    completed_at = data.get("completed_at")
    if (
        not isinstance(process_instance_key, str)
        or not process_instance_key
        or not isinstance(process_definition_id, str)
        or not process_definition_id
        or not isinstance(model_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", model_sha256)
        or process_state not in {"COMPLETED", "TERMINATED"}
        or not isinstance(completed_at, str)
    ):
        return jsonify({"error": "Trace completion metadata is invalid."}), 400
    try:
        completed_timestamp = datetime.fromisoformat(
            completed_at.replace("Z", "+00:00")
        )
    except ValueError:
        return jsonify({"error": "completed_at must be an ISO-8601 timestamp."}), 400
    if completed_timestamp.tzinfo is None:
        return jsonify(
            {"error": "completed_at must include a timezone offset."}
        ), 400

    event_store = event_store_path(engine)
    xes_file = xes_file_path(engine)
    metadata_file = trace_metadata_path(engine)
    with EVENT_STORE_LOCKS[engine]:
        try:
            trace_events, metadata_entries = trace_data_across_runs(
                LOG_ROOT, engine, case_id
            )
            events = read_event_store(event_store)
            metadata = read_trace_metadata(metadata_file)
        except (json.JSONDecodeError, OSError, ValueError):
            app.logger.exception("Unable to read trace data for case %s", case_id)
            return jsonify({"error": "Stored trace data is unavailable."}), 500

        if not trace_events:
            return jsonify({"error": f"Case {case_id!r} has no events to seal."}), 404

        sealed_metadata = next(
            (
                entry
                for entry in metadata_entries
                if entry.get("state") == "sealed"
            ),
            None,
        )
        if sealed_metadata is not None:
            if any(
                sealed_metadata.get(key) != value
                for key, value in (
                    ("process_instance_key", process_instance_key),
                    ("process_definition_id", process_definition_id),
                    ("model_sha256", model_sha256),
                    ("outcome", process_state),
                )
            ):
                return jsonify(
                    {"error": "Trace was already sealed with different metadata."}
                ), 409
            return jsonify(
                {"status": "already_sealed", "case_id": case_id}
            ), 200

        recorded_process_keys = {
            entry["process_instance_key"]
            for entry in metadata_entries
            if entry.get("process_instance_key")
        }
        if recorded_process_keys and recorded_process_keys != {process_instance_key}:
            return jsonify(
                {"error": "Process instance does not match the recorded trace."}
            ), 409
        trace_metadata = {}
        for entry in metadata_entries:
            trace_metadata.update(entry)
        trace_metadata.update(
            {
                "state": "sealed",
                "outcome": process_state,
                "process_instance_key": process_instance_key,
                "process_definition_id": process_definition_id,
                "model_sha256": model_sha256,
                "completed_at": completed_timestamp.isoformat(),
            }
        )
        metadata[case_id] = trace_metadata
        current_events = [
            event for event in events if event.get("case_id") != case_id
        ]
        events = current_events + trace_events
        try:
            write_json_store(events, event_store)
            write_trace_metadata(metadata, metadata_file)
            build_xes(events, xes_file, metadata)
        except (OSError, TypeError, ValueError):
            app.logger.exception("Unable to seal trace %s", case_id)
            return jsonify({"error": "Trace could not be sealed."}), 500

    print(
        f"[XES] Sealed case_id={case_id} process_instance_key={process_instance_key} "
        f"outcome={process_state}",
        flush=True,
    )
    return jsonify({"status": "sealed", "case_id": case_id}), 200


@app.get("/traces/bpmn/<case_id>")
def bpmn_trace_status(case_id):
    with EVENT_STORE_LOCKS["bpmn"]:
        try:
            case_events, metadata_entries = trace_data_across_runs(
                LOG_ROOT, "bpmn", case_id
            )
        except (json.JSONDecodeError, OSError, ValueError):
            app.logger.exception("Unable to read trace status for case %s", case_id)
            return jsonify({"error": "Stored trace data is unavailable."}), 500
    if not case_events:
        return jsonify({"error": f"Case {case_id!r} was not found."}), 404
    trace_metadata = next(
        (
            entry
            for entry in metadata_entries
            if entry.get("state") == "sealed"
        ),
        None,
    )
    if trace_metadata is None:
        trace_metadata = {}
        for metadata_entry in metadata_entries:
            trace_metadata.update(metadata_entry)
    if not trace_metadata:
        trace_metadata = {"state": "active"}
    return jsonify(
        {
            "case_id": case_id,
            "state": trace_metadata.get("state", "active"),
            "outcome": trace_metadata.get("outcome"),
            "completed_at": trace_metadata.get("completed_at"),
            "process_instance_key": trace_metadata.get("process_instance_key"),
            "process_definition_id": trace_metadata.get("process_definition_id"),
            "model_sha256": trace_metadata.get("model_sha256"),
            "events": [event.get("event", "unknown") for event in case_events],
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5010)
