"""BPMN XES parsing, token replay, and conformance report generation."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
from typing import Any, Protocol
import uuid
import xml.etree.ElementTree as ET

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
XES_AUDIT_PREFIXES = ("PreparednessEpisode", "PreparednessRefresh")
XES_CLOSURE_EVENTS = {"PreparednessEpisodeCleared", "Preparedness episode closed"}
XES_TECHNICAL_AUDIT_EVENTS = {
    "DMI forecast refresh received",
    "DMI forecast submitted to Siddhi",
}
XES_OUT_OF_SCOPE_POLICE_EVENTS = {
    "Police notified",
    "Police mobilized",
    "Citizen evacuation",
}
XES_SIMULATION_REFRESH_ACTIVITY_EVENTS = {
    "Process and evaluate DMI forecast",
    "Determine location-specific DMI warning category",
}
XES_INCOMPLETE_LIFECYCLES = {"failed", "skipped"}
DMI_FORECAST_MODEL_SCOPE = (
    "Disaster_Attention_Protocol_camunda.bpmn",
    "Process_0q7dfku",
)
BPMN_TASK_TYPES = {
    "task",
    "serviceTask",
    "userTask",
    "manualTask",
    "scriptTask",
    "sendTask",
    "receiveTask",
    "businessRuleTask",
}


class ConformanceInputError(ValueError):
    """Raised when selected conformance inputs cannot be checked."""


class ConformanceAdapter(Protocol):
    def run(self, **options: Any) -> dict[str, Any]:
        ...


class ConformanceEngine:
    """Dispatches checks to model-specific adapters and persists their reports."""

    def __init__(self, report_root: Path) -> None:
        self._report_root = report_root
        self._adapters: dict[str, ConformanceAdapter] = {}

    def register(self, engine: str, adapter: ConformanceAdapter) -> None:
        self._adapters[engine.lower()] = adapter

    def run(self, engine: str, **options: Any) -> dict[str, Any]:
        engine_key = engine.strip().lower()
        adapter = self._adapters.get(engine_key)
        if adapter is None:
            raise ConformanceInputError(
                f"Conformance checking for {engine_key.upper() or 'unknown'} "
                "models is not available."
            )

        report = adapter.run(**options)
        report_id = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid.uuid4().hex[:8]
        )
        report["report_id"] = report_id
        report_dir = self._report_root / engine_key / report_id
        report["report_path"] = str(report_dir)
        report_dir.mkdir(parents=True, exist_ok=False)
        _write_json_atomic(report_dir / "summary.json", report["summary"])
        _write_json_atomic(report_dir / "traces.json", report["traces"])
        _write_json_atomic(report_dir / "report.json", report)
        return report


def _write_json_atomic(path: Path, value: Any) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _bpmn_tag(name: str) -> str:
    return f"{{{BPMN_NS}}}{name}"


def _element_name(element: ET.Element) -> str:
    return element.get("name") or element.get("id") or "Unnamed BPMN element"


def _scope_key(model_file: str, process_id: str, scope_id: str) -> str:
    return json.dumps(
        [model_file, process_id, scope_id],
        separators=(",", ":"),
        ensure_ascii=True,
    )


def discover_bpmn_scopes(model_root: Path) -> list[dict[str, str]]:
    scopes: list[dict[str, str]] = []
    if not model_root.is_dir():
        return scopes

    for model_path in sorted(model_root.glob("*.bpmn")):
        try:
            root = ET.parse(model_path).getroot()
        except ET.ParseError as error:
            raise ConformanceInputError(
                f"Could not parse BPMN model {model_path.name}: {error}"
            ) from error

        for process in root.findall(_bpmn_tag("process")):
            process_id = process.get("id")
            if not process_id:
                continue
            process_name = _element_name(process)
            process_scope = {
                "key": _scope_key(model_path.name, process_id, process_id),
                "model_file": model_path.name,
                "process_id": process_id,
                "process_name": process_name,
                "scope_id": process_id,
                "scope_name": process_name,
                "scope_type": "Process",
            }
            scopes.append(process_scope)

            for subprocess in process.iter(_bpmn_tag("subProcess")):
                scope_id = subprocess.get("id")
                if not scope_id:
                    continue
                scope_name = _element_name(subprocess)
                scopes.append(
                    {
                        "key": _scope_key(model_path.name, process_id, scope_id),
                        "model_file": model_path.name,
                        "process_id": process_id,
                        "process_name": process_name,
                        "scope_id": scope_id,
                        "scope_name": scope_name,
                        "scope_type": "Subprocess",
                    }
                )
    return scopes


def available_xes_logs(log_root: Path) -> list[str]:
    xes_root = log_root / "bpmn" / "xes"
    if not xes_root.is_dir():
        return []
    return sorted(path.name for path in xes_root.glob("*.xes") if path.is_file())


def load_xes_traces(xes_path: Path, process_engine: str = "BPMN") -> list[dict[str, Any]]:
    try:
        root = ET.parse(xes_path).getroot()
    except ET.ParseError as error:
        raise ConformanceInputError(f"Could not parse XES log: {error}") from error
    except OSError as error:
        raise ConformanceInputError(f"Could not read XES log: {error}") from error

    traces: list[dict[str, Any]] = []
    for trace_index, trace_element in enumerate(
        element for element in root.iter() if _local_name(element.tag) == "trace"
    ):
        trace_attributes = _xes_attributes(trace_element)
        case_id = trace_attributes.get("concept:name")
        if not case_id:
            raise ConformanceInputError(
                f"XES trace {trace_index + 1} has no concept:name case identifier."
            )

        events: list[dict[str, Any]] = []
        for event_index, event_element in enumerate(
            child
            for child in trace_element
            if _local_name(child.tag) == "event"
        ):
            attributes = _xes_attributes(event_element)
            event_name = attributes.get("concept:name")
            if not event_name:
                raise ConformanceInputError(
                    f"Event {event_index + 1} in case {case_id} has no concept:name."
                )
            actual_engine = attributes.get("process_engine", process_engine).upper()
            if actual_engine != process_engine:
                raise ConformanceInputError(
                    f"Case {case_id} contains a {actual_engine} event; "
                    f"select a {process_engine} XES log."
                )
            timestamp_value = attributes.get("time:timestamp")
            timestamp = _parse_timestamp(timestamp_value)
            if timestamp is None:
                raise ConformanceInputError(
                    f"Event {event_index + 1} in case {case_id} has no time:timestamp."
                )
            events.append(
                {
                    "name": event_name,
                    "timestamp": timestamp_value,
                    "sort_timestamp": timestamp,
                    "attributes": attributes,
                }
            )
        events.sort(key=lambda event: event["sort_timestamp"])
        for event in events:
            del event["sort_timestamp"]
        trace_metadata = {
            key: value
            for key, value in trace_attributes.items()
            if key.startswith(("trace:", "process:"))
        }
        traces.append(
            {"case_id": case_id, "events": events, "metadata": trace_metadata}
        )
    return traces


def _xes_attributes(element: ET.Element) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for child in element:
        if child.get("key") and child.get("value") is not None:
            attributes[child.get("key", "")] = child.get("value", "")
    return attributes


def _is_terminal_sealed_trace(trace: dict[str, Any]) -> bool:
    metadata = trace.get("metadata", {})
    return (
        metadata.get("trace:state") == "sealed"
        and metadata.get("trace:outcome") in {"COMPLETED", "TERMINATED"}
    )


def _visible_activity_names(scope: ET.Element) -> set[str]:
    return {
        _element_name(element)
        for element in scope.iter()
        if _local_name(element.tag) in BPMN_TASK_TYPES
    }


def _replace_flow_node_references(
    scope: ET.Element,
    node_id: str,
    reference_name: str,
    removed_ids: set[str],
    added_ids: list[str],
) -> None:
    node = next(
        (element for element in scope.iter() if element.get("id") == node_id),
        None,
    )
    if node is None:
        return

    references = node.findall(_bpmn_tag(reference_name))
    for reference in references:
        if reference.text in removed_ids:
            node.remove(reference)
    existing_ids = {
        reference.text for reference in node.findall(_bpmn_tag(reference_name))
    }
    for reference_id in added_ids:
        if reference_id not in existing_ids:
            reference = ET.SubElement(node, _bpmn_tag(reference_name))
            reference.text = reference_id
            existing_ids.add(reference_id)


def _inline_call_activities(scope: ET.Element) -> None:
    for subprocess in scope.findall(_bpmn_tag("subProcess")):
        _inline_call_activities(subprocess)

    for call_activity in list(scope.findall(_bpmn_tag("callActivity"))):
        activity_id = call_activity.get("id")
        incoming_flows = [
            flow
            for flow in scope.findall(_bpmn_tag("sequenceFlow"))
            if flow.get("targetRef") == activity_id
        ]
        outgoing_flows = [
            flow
            for flow in scope.findall(_bpmn_tag("sequenceFlow"))
            if flow.get("sourceRef") == activity_id
        ]
        has_boundary_events = any(
            _local_name(element.tag) == "boundaryEvent"
            and element.get("attachedToRef") == activity_id
            for element in scope.iter()
        )
        outgoing_flow = outgoing_flows[0] if len(outgoing_flows) == 1 else None
        outgoing_flow_id = (
            outgoing_flow.get("id") if outgoing_flow is not None else None
        )
        target_id = (
            outgoing_flow.get("targetRef")
            if outgoing_flow is not None
            else None
        )
        incoming_flow = incoming_flows[0] if len(incoming_flows) == 1 else None
        incoming_flow_id = (
            incoming_flow.get("id") if incoming_flow is not None else None
        )
        if (
            not activity_id
            or incoming_flow is None
            or outgoing_flow is None
            or not incoming_flow_id
            or not outgoing_flow_id
            or not target_id
            or outgoing_flow.find(_bpmn_tag("conditionExpression")) is not None
            or has_boundary_events
            or call_activity.find(
                _bpmn_tag("multiInstanceLoopCharacteristics")
            )
            is not None
        ):
            raise ConformanceInputError(
                f"Call Activity {_element_name(call_activity)!r} cannot be "
                "replayed as a parent-process activity; it must have one "
                "unconditional incoming and outgoing sequence flow and no "
                "boundary or multi-instance behavior."
            )

        incoming_flow.set("targetRef", target_id)
        _replace_flow_node_references(
            scope,
            target_id,
            "incoming",
            {outgoing_flow_id},
            [incoming_flow_id],
        )
        scope.remove(call_activity)
        scope.remove(outgoing_flow)


def _inline_subprocesses(scope: ET.Element) -> None:
    for subprocess in list(scope.findall(_bpmn_tag("subProcess"))):
        _inline_subprocesses(subprocess)

        subprocess_id = subprocess.get("id")
        starts = subprocess.findall(_bpmn_tag("startEvent"))
        ends = subprocess.findall(_bpmn_tag("endEvent"))
        internal_flows = subprocess.findall(_bpmn_tag("sequenceFlow"))
        start_flows = [
            flow
            for flow in internal_flows
            if starts and flow.get("sourceRef") == starts[0].get("id")
        ]
        end_flows = [
            flow
            for flow in internal_flows
            if ends and flow.get("targetRef") == ends[0].get("id")
        ]
        incoming_flows = [
            flow
            for flow in scope.findall(_bpmn_tag("sequenceFlow"))
            if flow.get("targetRef") == subprocess_id
        ]
        outgoing_flows = [
            flow
            for flow in scope.findall(_bpmn_tag("sequenceFlow"))
            if flow.get("sourceRef") == subprocess_id
        ]
        has_boundary_events = any(
            _local_name(element.tag) == "boundaryEvent"
            and element.get("attachedToRef") == subprocess_id
            for element in scope.iter()
        )
        if (
            len(starts) != 1
            or len(ends) != 1
            or len(start_flows) != 1
            or not end_flows
            or not incoming_flows
            or len(outgoing_flows) != 1
            or has_boundary_events
            or any(
                _local_name(child.tag).endswith("EventDefinition")
                for child in list(starts[0]) + list(ends[0])
            )
        ):
            raise ConformanceInputError(
                f"Embedded subprocess {_element_name(subprocess)!r} cannot be "
                "flattened for process-scope conformance; it must have plain "
                "start/end events, one start sequence flow, and one outgoing "
                "sequence flow, without boundary events."
            )

        first_node_id = start_flows[0].get("targetRef")
        if not first_node_id:
            raise ConformanceInputError(
                f"Embedded subprocess {_element_name(subprocess)!r} has no "
                "valid start sequence flow."
            )
        incoming_ids = [flow.get("id") for flow in incoming_flows]
        if any(flow_id is None for flow_id in incoming_ids):
            raise ConformanceInputError(
                f"Embedded subprocess {_element_name(subprocess)!r} has an "
                "unidentified incoming sequence flow."
            )

        for flow in incoming_flows:
            flow.set("targetRef", first_node_id)
        _replace_flow_node_references(
            subprocess,
            first_node_id,
            "incoming",
            {start_flows[0].get("id", "")},
            [flow_id for flow_id in incoming_ids if flow_id is not None],
        )

        outgoing_flow = outgoing_flows[0]
        outgoing_id = outgoing_flow.get("id")
        outgoing_target = outgoing_flow.get("targetRef")
        if not outgoing_id or not outgoing_target:
            raise ConformanceInputError(
                f"Embedded subprocess {_element_name(subprocess)!r} has an "
                "invalid outgoing sequence flow."
            )

        existing_ids = {
            element.get("id")
            for element in scope.iter()
            if element.get("id") is not None
        }
        for index, end_flow in enumerate(end_flows):
            source_id = end_flow.get("sourceRef")
            if not source_id:
                raise ConformanceInputError(
                    f"Embedded subprocess {_element_name(subprocess)!r} has "
                    "an invalid end sequence flow."
                )
            replacement_id = f"{outgoing_id}__inline_{index + 1}"
            suffix = 1
            while replacement_id in existing_ids:
                replacement_id = (
                    f"{outgoing_id}__inline_{index + 1}_{suffix}"
                )
                suffix += 1
            existing_ids.add(replacement_id)
            replacement = deepcopy(outgoing_flow)
            replacement.set("id", replacement_id)
            replacement.set("sourceRef", source_id)
            scope.append(replacement)
            _replace_flow_node_references(
                subprocess,
                source_id,
                "outgoing",
                {end_flow.get("id", "")},
                [replacement_id],
            )
            _replace_flow_node_references(
                scope,
                outgoing_target,
                "incoming",
                {outgoing_id},
                [replacement_id],
            )

        for child in list(subprocess):
            if child is starts[0] or child is ends[0]:
                continue
            if child is start_flows[0] or child in end_flows:
                continue
            subprocess.remove(child)
            scope.append(child)

        scope.remove(subprocess)
        scope.remove(outgoing_flow)


def _exclude_timer_start_branches(process: ET.Element) -> list[str]:
    starts = process.findall(_bpmn_tag("startEvent"))
    timer_starts = [
        start
        for start in starts
        if start.find(_bpmn_tag("timerEventDefinition")) is not None
    ]
    other_starts = [start for start in starts if start not in timer_starts]
    if not timer_starts or not other_starts:
        return []

    outgoing: dict[str, list[str]] = {}
    flows = process.findall(_bpmn_tag("sequenceFlow"))
    for flow in flows:
        source_id = flow.get("sourceRef")
        target_id = flow.get("targetRef")
        if source_id and target_id:
            outgoing.setdefault(source_id, []).append(target_id)

    def reachable_from(start_id: str) -> set[str]:
        reachable = {start_id}
        pending = [start_id]
        while pending:
            for target_id in outgoing.get(pending.pop(), []):
                if target_id not in reachable:
                    reachable.add(target_id)
                    pending.append(target_id)
        return reachable

    timer_nodes = set().union(
        *(reachable_from(start.get("id", "")) for start in timer_starts)
    )
    other_nodes = set().union(
        *(reachable_from(start.get("id", "")) for start in other_starts)
    )
    removed_node_ids = (timer_nodes - other_nodes) | {
        start.get("id", "") for start in timer_starts
    }
    return _remove_process_nodes(process, removed_node_ids)


def _remove_process_nodes(
    process: ET.Element,
    node_ids: set[str],
    flow_ids: set[str] | None = None,
) -> list[str]:
    flows = process.findall(_bpmn_tag("sequenceFlow"))
    removed_flow_ids = set(flow_ids or ())
    removed_flow_ids.update(
        flow.get("id", "")
        for flow in flows
        if flow.get("sourceRef") in node_ids or flow.get("targetRef") in node_ids
    )
    removed_roots = [
        element for element in process if element.get("id") in node_ids
    ]
    excluded_activities = sorted(
        {
            _element_name(element)
            for root in removed_roots
            for element in root.iter()
            if _local_name(element.tag) in BPMN_TASK_TYPES
        }
    )

    for element in list(process):
        if element in removed_roots or (
            _local_name(element.tag) == "sequenceFlow"
            and element.get("id") in removed_flow_ids
        ):
            process.remove(element)

    for element in process.iter():
        for reference in list(element):
            if (
                _local_name(reference.tag) in {"incoming", "outgoing"}
                and reference.text in removed_flow_ids
            ) or (
                _local_name(reference.tag) == "flowNodeRef"
                and reference.text in node_ids
            ):
                element.remove(reference)

    return excluded_activities


def _bridge_message_catch_events(scope: ET.Element) -> list[str]:
    bridged_events = []
    for subprocess in scope.findall(_bpmn_tag("subProcess")):
        bridged_events.extend(_bridge_message_catch_events(subprocess))

    for event in list(scope.findall(_bpmn_tag("intermediateCatchEvent"))):
        if event.find(_bpmn_tag("messageEventDefinition")) is None:
            continue
        event_id = event.get("id")
        incoming_flows = [
            flow
            for flow in scope.findall(_bpmn_tag("sequenceFlow"))
            if flow.get("targetRef") == event_id
        ]
        outgoing_flows = [
            flow
            for flow in scope.findall(_bpmn_tag("sequenceFlow"))
            if flow.get("sourceRef") == event_id
        ]
        if len(incoming_flows) != 1 or len(outgoing_flows) != 1:
            continue

        incoming_flow = incoming_flows[0]
        outgoing_flow = outgoing_flows[0]
        incoming_id = incoming_flow.get("id", "")
        outgoing_id = outgoing_flow.get("id", "")
        target_id = outgoing_flow.get("targetRef")
        incoming_flow.set("targetRef", target_id or "")
        scope.remove(outgoing_flow)
        scope.remove(event)

        for element in scope.iter():
            for reference in list(element):
                if (
                    _local_name(reference.tag) == "flowNodeRef"
                    and reference.text == event_id
                ):
                    element.remove(reference)
                elif (
                    _local_name(reference.tag) in {"incoming", "outgoing"}
                    and reference.text == outgoing_id
                ):
                    if (
                        element.get("id") == target_id
                        and _local_name(reference.tag) == "incoming"
                    ):
                        reference.text = incoming_id
                    else:
                        element.remove(reference)

        bridged_events.append(_element_name(event))

    return sorted(set(bridged_events))


def _select_default_no_warning_route(process: ET.Element) -> None:
    gateway = next(
        (
            element
            for element in process.findall(_bpmn_tag("exclusiveGateway"))
            if element.get("id") == "Gateway_1gvrtgp"
        ),
        None,
    )
    if gateway is None:
        raise ConformanceInputError(
            "The DMI no-warning replay route could not find its BPMN gateway."
        )
    default_flow_id = gateway.get("default")
    flows = process.findall(_bpmn_tag("sequenceFlow"))
    default_flow = next(
        (flow for flow in flows if flow.get("id") == default_flow_id),
        None,
    )
    if default_flow is None:
        raise ConformanceInputError(
            "The DMI no-warning replay route has no default BPMN flow."
        )
    default_target_id = default_flow.get("targetRef")
    default_target = next(
        (element for element in process if element.get("id") == default_target_id),
        None,
    )
    if (
        default_target is None
        or _local_name(default_target.tag) != "endEvent"
        or _element_name(default_target) != "No new episode opened; refresh complete"
    ):
        raise ConformanceInputError(
            "The DMI no-warning replay route does not lead to its expected end event."
        )

    branch_flows = [
        flow
        for flow in flows
        if flow.get("sourceRef") == gateway.get("id")
        and flow.get("id") != default_flow_id
    ]
    if not branch_flows:
        return

    outgoing: dict[str, list[str]] = {}
    for flow in flows:
        source_id = flow.get("sourceRef")
        target_id = flow.get("targetRef")
        if source_id and target_id:
            outgoing.setdefault(source_id, []).append(target_id)

    def reachable_from(start_id: str) -> set[str]:
        reachable = {start_id}
        pending = [start_id]
        while pending:
            for target_id in outgoing.get(pending.pop(), []):
                if target_id not in reachable:
                    reachable.add(target_id)
                    pending.append(target_id)
        return reachable

    default_nodes = reachable_from(default_target_id or "")
    branch_nodes = set().union(
        *(reachable_from(flow.get("targetRef", "")) for flow in branch_flows)
    )
    removed_node_ids = branch_nodes - default_nodes - {gateway.get("id", "")}
    _remove_process_nodes(
        process,
        removed_node_ids,
        {flow.get("id", "") for flow in branch_flows},
    )


def _extract_bpmn_scope(
    model_path: Path,
    process_id: str,
    scope_id: str,
    output_path: Path,
    *,
    exclude_timer_start_branches: bool = False,
    bridge_message_events: bool = False,
    select_no_warning_route: bool = False,
) -> tuple[ET.Element, str, set[str], list[str]]:
    try:
        tree = ET.parse(model_path)
    except ET.ParseError as error:
        raise ConformanceInputError(
            f"Could not parse BPMN model {model_path.name}: {error}"
        ) from error
    except OSError as error:
        raise ConformanceInputError(
            f"Could not read BPMN model {model_path.name}: {error}"
        ) from error

    root = tree.getroot()
    process = next(
        (
            candidate
            for candidate in root.findall(_bpmn_tag("process"))
            if candidate.get("id") == process_id
        ),
        None,
    )
    if process is None:
        raise ConformanceInputError(
            f"Process {process_id!r} was not found in {model_path.name}."
        )
    process_activity_names = _visible_activity_names(process)

    if scope_id == process_id:
        scoped_process = deepcopy(process)
        activity_scope = scoped_process
        scope_name = _element_name(process)
        replay_adjustments = []
        if exclude_timer_start_branches:
            excluded_activities = _exclude_timer_start_branches(scoped_process)
            if excluded_activities:
                replay_adjustments.append(
                    "Excluded timer-start branch activities: "
                    + ", ".join(excluded_activities)
                )
        if bridge_message_events:
            bridged_events = _bridge_message_catch_events(scoped_process)
            if bridged_events:
                replay_adjustments.append(
                    "Bridged unlogged message events: "
                    + ", ".join(bridged_events)
                )
        if select_no_warning_route:
            _select_default_no_warning_route(scoped_process)
            replay_adjustments.append(
                "Selected the default route for dmi_warning_category=NONE."
            )
    else:
        activity_scope = next(
            (
                candidate
                for candidate in process.iter(_bpmn_tag("subProcess"))
                if candidate.get("id") == scope_id
            ),
            None,
        )
        if activity_scope is None:
            raise ConformanceInputError(
                f"Subprocess {scope_id!r} was not found in process {process_id!r}."
            )
        scope_name = _element_name(activity_scope)
        scoped_process = ET.Element(
            _bpmn_tag("process"),
            {
                "id": f"Conformance_{scope_id}",
                "name": scope_name,
                "isExecutable": "true",
            },
        )
        for child in activity_scope:
            if _local_name(child.tag) != "laneSet":
                scoped_process.append(deepcopy(child))
        replay_adjustments = []

    _inline_call_activities(scoped_process)
    _inline_subprocesses(scoped_process)

    for child in list(root):
        if _local_name(child.tag) in {"process", "collaboration", "BPMNDiagram"}:
            root.remove(child)
    root.append(scoped_process)
    ET.ElementTree(root).write(
        output_path,
        encoding="utf-8",
        xml_declaration=True,
    )
    return activity_scope, scope_name, process_activity_names, replay_adjustments


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise ConformanceInputError(
            f"Invalid XES time:timestamp value {value!r}."
        ) from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _event_evidence(attributes: dict[str, str]) -> dict[str, str]:
    evidence_keys = {
        "org:resource",
        "poess:event_id",
        "error",
        "payload:process_name",
        "payload:refresh_id",
        "payload:location_id",
        "payload:event_type",
        "payload:transition",
        "payload:status",
        "payload:alert_level",
        "payload:dmi_warning_category",
        "payload:time_to_critical_hours",
        "payload:forecast_value_cm",
        "payload:critical_level_cm",
        "payload:lifecycle",
        "payload:task_type",
        "payload:trace_class",
        "payload:origin",
        "payload:process_mode",
    }
    return {
        key: value
        for key, value in attributes.items()
        if key in evidence_keys
    }


def _select_terminal_traces(
    traces: list[dict[str, Any]], case_id: str, log_file: str
) -> list[dict[str, Any]]:
    if case_id:
        selected = next(
            (trace for trace in traces if trace["case_id"] == case_id),
            None,
        )
        if selected is None:
            raise ConformanceInputError(f"Case {case_id!r} was not found in {log_file}.")
        if not _is_terminal_sealed_trace(selected):
            raise ConformanceInputError(
                f"Case {case_id!r} is not a terminal, sealed BPMN trace yet."
            )
        return [selected]

    selected = [
        trace for trace in traces if _is_terminal_sealed_trace(trace)
    ]
    if not selected:
        raise ConformanceInputError(
            "The selected XES log contains no terminal, sealed BPMN traces."
        )
    return selected


def _episode_state(trace: dict[str, Any]) -> str:
    state = "unknown"
    for event in trace["events"]:
        attributes = event["attributes"]
        event_type = attributes.get("payload:event_type")
        transition = attributes.get("payload:transition")
        if (
            event["name"] in XES_CLOSURE_EVENTS
            or event_type == "episode_cleared"
            or transition in {"clear", "cleared"}
        ):
            state = "closed"
        elif transition in {"opened", "escalated", "continued"}:
            state = "open"
    return state


def _validate_trace_model_identity(
    traces: list[dict[str, Any]], process_id: str, model_sha256: str
) -> None:
    for trace in traces:
        metadata = trace["metadata"]
        recorded_process_id = metadata.get("trace:process_definition_id")
        if recorded_process_id and recorded_process_id != process_id:
            raise ConformanceInputError(
                f"Case {trace['case_id']!r} was executed by BPMN process "
                f"{recorded_process_id!r}, not {process_id!r}."
            )

        recorded_model_sha256 = metadata.get("trace:model_sha256")
        if recorded_model_sha256 and recorded_model_sha256 != model_sha256:
            raise ConformanceInputError(
                f"Case {trace['case_id']!r} was executed with a different "
                "BPMN model version than the selected model file."
            )


def _prepare_replay_inputs(
    traces: list[dict[str, Any]],
    visible_activities: set[str],
    process_activity_names: set[str],
    event_type: Any,
    event_log_type: Any,
    trace_type: Any,
) -> tuple[Any, list[dict[str, Any]], list[dict[str, Any]]]:
    event_log = event_log_type()
    replay_cases = []
    skipped_cases = []

    for trace in traces:
        process_outcome = trace["metadata"].get("trace:outcome", "UNKNOWN")
        episode_state = _episode_state(trace)
        if process_outcome != "COMPLETED":
            skipped_cases.append(
                {
                    "case_id": trace["case_id"],
                    "process_outcome": process_outcome,
                    "trace_metadata": {
                        key: value
                        for key, value in trace["metadata"].items()
                        if key != "trace:model_sha256"
                    },
                    "episode_state": episode_state,
                    "episode_closed": (
                        True
                        if episode_state == "closed"
                        else False
                        if episode_state == "open"
                        else None
                    ),
                    "activities": [],
                    "events": [],
                    "ignored_audit_events": [],
                    "ignored_lifecycle_events": [],
                    "incomplete_activity_lifecycles": [],
                    "out_of_scope_events": [],
                    "ignored_simulation_events": [],
                    "unmapped_activities": [],
                    "event_count": len(trace["events"]),
                    "status": "not_evaluated",
                    "reason": (
                        "Process terminated before normal completion; "
                        "control-flow conformance was not evaluated."
                    ),
                }
            )
            continue

        mapped_events = []
        ignored_events = []
        ignored_lifecycle_events = []
        incomplete_activity_lifecycles = []
        out_of_scope_events = []
        ignored_simulation_events = []
        unknown_activities = []
        episode_closed = (
            True
            if episode_state == "closed"
            else False
            if episode_state == "open"
            else None
        )
        pm_trace = trace_type(attributes={"concept:name": trace["case_id"]})
        completed_lifecycle_counts = Counter(
            (
                event["name"],
                event["attributes"].get("payload:refresh_id"),
            )
            for event in trace["events"]
            if event["attributes"].get("payload:lifecycle") == "complete"
        )
        paired_started_lifecycles: Counter[tuple[str, str | None]] = Counter()

        for event in trace["events"]:
            event_name = event["name"]
            event_attributes = event["attributes"]
            trace_class = event_attributes.get("payload:trace_class")
            if (
                event_attributes.get("payload:origin") == "simulation"
                and event_attributes.get("payload:process_mode") == "shared"
                and event_name in XES_SIMULATION_REFRESH_ACTIVITY_EVENTS
            ):
                ignored_simulation_events.append(
                    {
                        "event": event_name,
                        "refresh_id": event_attributes.get("payload:refresh_id"),
                        "origin": "simulation",
                        "process_mode": "shared",
                    }
                )
                continue
            if event_name in XES_CLOSURE_EVENTS:
                ignored_events.append(event_name)
                continue
            if trace_class == "audit":
                ignored_events.append(event_name)
                continue
            elif (
                trace_class == "out_of_scope"
                and event_name not in visible_activities
            ):
                out_of_scope_events.append(event_name)
                continue
            elif (
                trace_class not in {"activity", "out_of_scope"}
                and (
                    event_name.startswith(XES_AUDIT_PREFIXES)
                    or event_name in XES_TECHNICAL_AUDIT_EVENTS
                )
            ):
                ignored_events.append(event_name)
                continue

            if (
                event_name not in visible_activities
                and event_name in process_activity_names
            ):
                out_of_scope_events.append(event_name)
                continue

            if (
                event_name in XES_OUT_OF_SCOPE_POLICE_EVENTS
                and event_attributes.get("org:resource") == "police"
                and event_name not in visible_activities
            ):
                out_of_scope_events.append(event_name)
                continue

            lifecycle = event_attributes.get("payload:lifecycle")
            refresh_id = event_attributes.get("payload:refresh_id")
            lifecycle_key = (event_name, refresh_id)
            if lifecycle == "complete":
                completed_lifecycle_counts[lifecycle_key] -= 1
            if lifecycle == "started":
                if (
                    event_name in visible_activities
                    and paired_started_lifecycles[lifecycle_key]
                    < completed_lifecycle_counts[lifecycle_key]
                ):
                    paired_started_lifecycles[lifecycle_key] += 1
                    ignored_lifecycle_events.append(event_name)
                else:
                    incomplete_activity_lifecycles.append(event_name)
                    if event_name not in visible_activities:
                        unknown_activities.append(event_name)
                continue
            if lifecycle in XES_INCOMPLETE_LIFECYCLES:
                incomplete_activity_lifecycles.append(event_name)
                if event_name not in visible_activities:
                    unknown_activities.append(event_name)
                continue

            if event_name not in visible_activities:
                unknown_activities.append(event_name)

            attributes: dict[str, Any] = {"concept:name": event_name}
            timestamp = _parse_timestamp(event["timestamp"])
            if timestamp is not None:
                attributes["time:timestamp"] = timestamp
            pm_trace.append(event_type(attributes))
            mapped_events.append(
                {
                    "event": event_name,
                    "activity": event_name,
                    "timestamp": event["timestamp"],
                    "evidence": _event_evidence(event["attributes"]),
                }
            )

        case_result = {
            "case_id": trace["case_id"],
            "trace_metadata": {
                key: value
                for key, value in trace["metadata"].items()
                if key != "trace:model_sha256"
            },
            "process_outcome": process_outcome,
            "episode_state": episode_state,
            "episode_closed": episode_closed,
            "activities": [item["activity"] for item in mapped_events],
            "events": mapped_events,
            "ignored_audit_events": sorted(set(ignored_events)),
            "ignored_lifecycle_events": sorted(set(ignored_lifecycle_events)),
            "incomplete_activity_lifecycles": sorted(
                set(incomplete_activity_lifecycles)
            ),
            "out_of_scope_events": sorted(set(out_of_scope_events)),
            "ignored_simulation_events": ignored_simulation_events,
            "unmapped_activities": sorted(set(unknown_activities)),
            "event_count": len(trace["events"]),
        }
        if not mapped_events and not incomplete_activity_lifecycles:
            case_result.update(
                {
                    "status": "not_evaluated",
                    "reason": "No BPMN activity events remain after filtering.",
                }
            )
            skipped_cases.append(case_result)
            continue

        replay_cases.append(case_result)
        event_log.append(pm_trace)

    return event_log, replay_cases, skipped_cases


def _is_dmi_forecast_trace(trace: dict[str, Any]) -> bool:
    return any(
        event["attributes"].get("payload:origin") == "dmi"
        and event["name"] in XES_SIMULATION_REFRESH_ACTIVITY_EVENTS
        for event in trace["events"]
    )


def _dmi_forecast_category(trace: dict[str, Any]) -> str | None:
    for event in reversed(trace["events"]):
        attributes = event["attributes"]
        if (
            event["name"] == "Determine location-specific DMI warning category"
            and attributes.get("payload:origin") == "dmi"
        ):
            category = attributes.get("payload:dmi_warning_category")
            return category.upper() if isinstance(category, str) else None
    return None


def _classify_replay_results(
    replay_cases: list[dict[str, Any]],
    replay_results: list[dict[str, Any]],
    skipped_cases: list[dict[str, Any]],
    selected_traces: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    checked_cases = []
    for case_result, replay in zip(replay_cases, replay_results):
        is_fit = bool(replay.get("trace_is_fit", False))
        missing_tokens = int(replay.get("missing_tokens", 0))
        remaining_tokens = int(replay.get("remaining_tokens", 0))
        if case_result["incomplete_activity_lifecycles"]:
            status = "non_conformant"
        elif is_fit:
            status = "conformant"
        elif (
            not case_result["episode_closed"]
            and missing_tokens == 0
            and remaining_tokens > 0
        ):
            status = "incomplete"
        else:
            status = "non_conformant"

        case_result.update(
            {
                "status": status,
                "trace_fitness": float(replay.get("trace_fitness", 0.0)),
                "missing_tokens": missing_tokens,
                "remaining_tokens": remaining_tokens,
                "consumed_tokens": int(replay.get("consumed_tokens", 0)),
                "produced_tokens": int(replay.get("produced_tokens", 0)),
            }
        )
        checked_cases.append(case_result)

    case_results = checked_cases + skipped_cases
    trace_order = {
        trace["case_id"]: index for index, trace in enumerate(selected_traces)
    }
    return sorted(case_results, key=lambda case: trace_order[case["case_id"]])


class BpmnConformanceAdapter:
    def __init__(self, log_root: Path, model_root: Path) -> None:
        self._log_root = log_root
        self._model_root = model_root

    def run(
        self,
        *,
        log_file: str,
        model_file: str,
        process_id: str,
        scope_id: str,
        case_id: str = "",
    ) -> dict[str, Any]:
        if Path(log_file).name != log_file or not log_file.endswith(".xes"):
            raise ConformanceInputError("Select a BPMN XES file from the log list.")
        if Path(model_file).name != model_file or not model_file.endswith(".bpmn"):
            raise ConformanceInputError("Select a BPMN model from the model list.")
        log_path = self._log_root / "bpmn" / "xes" / log_file
        model_path = self._model_root / model_file
        if not log_path.is_file():
            raise ConformanceInputError(f"XES log {log_file!r} does not exist.")
        if not model_path.is_file():
            raise ConformanceInputError(f"BPMN model {model_file!r} does not exist.")

        scopes = discover_bpmn_scopes(self._model_root)
        selected_scope = next(
            (
                scope
                for scope in scopes
                if scope["model_file"] == model_file
                and scope["process_id"] == process_id
                and scope["scope_id"] == scope_id
            ),
            None,
        )
        if selected_scope is None:
            raise ConformanceInputError(
                "The selected BPMN process scope is no longer available."
            )

        all_traces = load_xes_traces(log_path)
        selected_traces = _select_terminal_traces(all_traces, case_id, log_file)

        model_sha256 = _sha256(model_path)
        _validate_trace_model_identity(
            selected_traces, process_id, model_sha256
        )

        with tempfile.TemporaryDirectory(prefix="bpmn-conformance-") as directory:
            try:
                import pm4py
                from pm4py.objects.log.obj import Event, EventLog, Trace
            except ImportError as error:
                raise ConformanceInputError(
                    "PM4Py is not installed; install the event-log service requirements."
                ) from error

            use_forecast_scope = (
                model_file == DMI_FORECAST_MODEL_SCOPE[0]
                and process_id == DMI_FORECAST_MODEL_SCOPE[1]
                and scope_id == process_id
                and selected_scope["scope_type"] == "Process"
            )
            dmi_forecast_traces = (
                [
                    trace
                    for trace in selected_traces
                    if _is_dmi_forecast_trace(trace)
                ]
                if use_forecast_scope
                else []
            )
            dmi_case_ids = {trace["case_id"] for trace in dmi_forecast_traces}
            dmi_no_warning_traces = [
                trace
                for trace in dmi_forecast_traces
                if _dmi_forecast_category(trace) == "NONE"
            ]
            dmi_other_traces = [
                trace
                for trace in dmi_forecast_traces
                if _dmi_forecast_category(trace) != "NONE"
            ]
            trace_groups = []
            if dmi_forecast_traces:
                non_dmi_traces = [
                    trace
                    for trace in selected_traces
                    if trace["case_id"] not in dmi_case_ids
                ]
                if non_dmi_traces:
                    trace_groups.append(
                        (non_dmi_traces, False, False, False)
                    )
                if dmi_other_traces:
                    trace_groups.append(
                        (dmi_other_traces, True, True, False)
                    )
                if dmi_no_warning_traces:
                    trace_groups.append(
                        (dmi_no_warning_traces, True, True, True)
                    )
            else:
                trace_groups.append((selected_traces, False, False, False))
            replay_cases = []
            replay_results = []
            skipped_cases = []
            replay_adjustments_used: set[str] = set()

            for group_index, (
                trace_group,
                exclude_timer_branches,
                bridge_message_events,
                select_no_warning_route,
            ) in enumerate(trace_groups):
                scoped_model_path = Path(directory) / f"scope-{group_index}.bpmn"
                (
                    activity_scope,
                    scope_name,
                    process_activity_names,
                    replay_adjustments,
                ) = _extract_bpmn_scope(
                    model_path,
                    process_id,
                    scope_id,
                    scoped_model_path,
                    exclude_timer_start_branches=exclude_timer_branches,
                    bridge_message_events=bridge_message_events,
                    select_no_warning_route=select_no_warning_route,
                )
                replay_adjustments_used.update(replay_adjustments)
                visible_activities = _visible_activity_names(activity_scope)
                try:
                    bpmn_model = pm4py.read_bpmn(str(scoped_model_path))
                    petri_net, initial_marking, final_marking = (
                        pm4py.convert_to_petri_net(bpmn_model)
                    )
                except (ValueError, TypeError, KeyError) as error:
                    raise ConformanceInputError(
                        f"PM4Py could not convert the selected BPMN scope: {error}"
                    ) from error

                event_log, group_cases, group_skipped = _prepare_replay_inputs(
                    trace_group,
                    visible_activities,
                    process_activity_names,
                    Event,
                    EventLog,
                    Trace,
                )
                if replay_adjustments:
                    for case in group_cases + group_skipped:
                        case["replay_adjustments"] = replay_adjustments

                if group_cases:
                    try:
                        group_results = (
                            pm4py.conformance_diagnostics_token_based_replay(
                                event_log,
                                petri_net,
                                initial_marking,
                                final_marking,
                            )
                        )
                    except (ValueError, TypeError, KeyError) as error:
                        raise ConformanceInputError(
                            "Could not replay traces against the selected BPMN scope: "
                            f"{error}"
                        ) from error
                else:
                    group_results = []

                replay_cases.extend(group_cases)
                replay_results.extend(group_results)
                skipped_cases.extend(group_skipped)

        all_case_results = _classify_replay_results(
            replay_cases,
            replay_results,
            skipped_cases,
            selected_traces,
        )
        conformant_count = sum(
            case["status"] == "conformant" for case in all_case_results
        )
        non_conformant_count = sum(
            case["status"] == "non_conformant" for case in all_case_results
        )
        incomplete_count = sum(
            case["status"] == "incomplete" for case in all_case_results
        )
        fitness_values = [
            case["trace_fitness"]
            for case in all_case_results
            if "trace_fitness" in case
        ]
        average_conformance_score = (
            sum(fitness_values) / len(fitness_values) if fitness_values else None
        )
        summary = {
            "engine": "BPMN",
            "algorithm": "PM4Py token-based replay",
            "scope": {
                "model_file": model_file,
                "process_id": process_id,
                "process_name": selected_scope["process_name"],
                "scope_id": scope_id,
                "scope_name": scope_name,
                "scope_type": selected_scope["scope_type"],
            },
            "source": {
                "xes_file": log_file,
                "case_filter": case_id or None,
            },
            "counts": {
                "traces_in_log": len(all_traces),
                "traces_selected": len(selected_traces),
                "traces_not_sealed": sum(
                    trace["metadata"].get("trace:state") != "sealed"
                    for trace in all_traces
                ),
                "traces_not_completed": sum(
                    trace["metadata"].get("trace:outcome") != "COMPLETED"
                    for trace in all_traces
                ),
                "traces_terminated": sum(
                    trace["metadata"].get("trace:state") == "sealed"
                    and trace["metadata"].get("trace:outcome") == "TERMINATED"
                    for trace in all_traces
                ),
                "traces_evaluated": len(replay_cases),
                "traces_not_evaluated": len(skipped_cases),
                "traces_simulation_excluded": sum(
                    case.get("reason_code") == "simulation_parent_scope"
                    for case in all_case_results
                ),
                "conformant": conformant_count,
                "non_conformant": non_conformant_count,
                "incomplete": incomplete_count,
            },
            "average_conformance_score": average_conformance_score,
            "average_trace_fitness": average_conformance_score,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "notes": [
                "Control-flow replay only; BPMN data conditions are not evaluated.",
                "Known preparedness, refresh, and forecast-integration audit events are reported as ignored metadata.",
                "Paired activity start/completion events replay once; failed or unpaired activity lifecycles are non-conformant.",
                "Known police actions outside the selected process scope are reported separately.",
                "Known BPMN activities outside the selected scope are reported separately and excluded from replay.",
                "Forecast evaluation and category events from shared simulation refreshes are excluded from replay; simulation origin alone does not exclude the whole trace.",
                "Completed, sealed traces are evaluated; terminated, sealed traces are reported as not evaluated. Model identity is checked against trace metadata when available.",
            ],
        }
        if replay_adjustments_used:
            summary["notes"].append(
                "Trace-specific replay normalization was applied where indicated "
                "in the case details."
            )
        return {"summary": summary, "traces": all_case_results}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
