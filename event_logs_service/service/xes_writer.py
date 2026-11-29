import json
import os
import xml.etree.ElementTree as ET

from event_log_store import utc_now_iso


def xes_attribute_value(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _add_xes_extension(root, name, prefix, uri):
    ET.SubElement(
        root,
        "extension",
        {"name": name, "prefix": prefix, "uri": uri},
    )


def _add_xes_trace(root, case_id, events, metadata):
    trace = ET.SubElement(root, "trace")
    ET.SubElement(trace, "string", {"key": "concept:name", "value": str(case_id)})

    for key in (
        "state",
        "outcome",
        "process_instance_key",
        "process_definition_id",
        "model_sha256",
    ):
        value = metadata.get(key)
        if value is not None:
            ET.SubElement(
                trace,
                "string",
                {"key": f"trace:{key}", "value": str(value)},
            )
    for key in ("opened_at", "completed_at"):
        value = metadata.get(key)
        if value is not None:
            ET.SubElement(
                trace,
                "date",
                {"key": f"trace:{key}", "value": str(value)},
            )

    for event in events:
        _add_xes_event(trace, event)


def _add_xes_event(trace, event):
    event_element = ET.SubElement(trace, "event")
    attributes = (
        ("string", "concept:name", event.get("event", "unknown")),
        (
            "string",
            "process_engine",
            str(event.get("process_engine", "bpmn")).upper(),
        ),
        ("date", "time:timestamp", event.get("timestamp", utc_now_iso())),
        ("string", "org:resource", event.get("role", "system")),
    )
    for element_type, key, value in attributes:
        ET.SubElement(
            event_element,
            element_type,
            {"key": key, "value": str(value)},
        )
<<<<<<< HEAD
    if event.get("event_id") is not None:
        ET.SubElement(
            event_element,
            "string",
            {"key": "poess:event_id", "value": str(event["event_id"])},
        )
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)

    for key in ("order_id", "case_id", "error"):
        if event.get(key):
            ET.SubElement(
                event_element,
                "string",
                {"key": key, "value": str(event[key])},
            )

    payload = event.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {"raw": payload}

    if isinstance(payload, dict):
        for key, value in payload.items():
            if value is not None:
                ET.SubElement(
                    event_element,
                    "string",
                    {
                        "key": f"payload:{key}",
                        "value": xes_attribute_value(value),
                    },
                )
    elif payload is not None:
        ET.SubElement(
            event_element,
            "string",
            {"key": "payload:raw", "value": str(payload)},
        )


def build_xes(events, xes_file, trace_metadata=None):
    root = ET.Element(
        "log",
        {
            "xes.version": "2.0",
            "xes.features": "nested-attributes",
            "openxes.version": "1.0RC7",
        },
    )
    _add_xes_extension(
        root,
        "concept",
        "concept",
        "http://www.xes-standard.org/concept.xesext",
    )
    _add_xes_extension(
        root,
        "POESS trace lifecycle",
        "trace",
        "urn:poess:trace-lifecycle",
    )
    _add_xes_extension(
        root,
        "time",
        "time",
        "http://www.xes-standard.org/time.xesext",
    )
    _add_xes_extension(
        root,
        "org",
        "org",
        "http://www.xes-standard.org/org.xesext",
    )

    global_trace = ET.SubElement(root, "global", {"scope": "trace"})
    ET.SubElement(global_trace, "string", {"key": "concept:name", "value": "name"})
    global_event = ET.SubElement(root, "global", {"scope": "event"})
    ET.SubElement(global_event, "string", {"key": "concept:name", "value": "name"})
    ET.SubElement(
        global_event,
        "date",
        {"key": "time:timestamp", "value": "2024-01-01T00:00:00.000+00:00"},
    )
    ET.SubElement(
        global_event,
        "string",
        {"key": "org:resource", "value": "resource"},
    )
    ET.SubElement(
        root,
        "classifier",
        {"name": "Event Name", "keys": "concept:name"},
    )

    grouped_events = {}
    for event in events:
        case_id = event.get("case_id", "UNKNOWN_CASE")
        grouped_events.setdefault(case_id, []).append(event)

    metadata_by_case = trace_metadata or {}
    for case_id, case_events in grouped_events.items():
        _add_xes_trace(
            root,
            case_id,
            case_events,
            metadata_by_case.get(case_id, {}),
        )

    ET.indent(root)
    temporary_path = xes_file.with_suffix(xes_file.suffix + ".tmp")
    try:
        ET.ElementTree(root).write(
            temporary_path,
            encoding="utf-8",
            xml_declaration=True,
        )
        os.replace(temporary_path, xes_file)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
