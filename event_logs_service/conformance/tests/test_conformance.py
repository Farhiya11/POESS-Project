import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest


EVENT_LOGS_ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = EVENT_LOGS_ROOT / "service"
PROJECT_ROOT = EVENT_LOGS_ROOT.parent
APP_PATH = SERVICE_DIR / "app.py"
BPMN_MODEL = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
             targetNamespace="urn:test">
  <process id="Process_test" name="Test process" isExecutable="true">
    <startEvent id="Start_test"><outgoing>Flow_start_task</outgoing></startEvent>
    <task id="Task_review" name="Review request">
      <incoming>Flow_start_task</incoming>
      <outgoing>Flow_task_end</outgoing>
    </task>
    <endEvent id="End_test"><incoming>Flow_task_end</incoming></endEvent>
    <sequenceFlow id="Flow_start_task" sourceRef="Start_test" targetRef="Task_review" />
    <sequenceFlow id="Flow_task_end" sourceRef="Task_review" targetRef="End_test" />
  </process>
</definitions>
"""
BPMN_WITH_TIMER_START_BRANCH = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
             targetNamespace="urn:test">
  <process id="Process_0q7dfku" name="Coastal Preparedness Response" isExecutable="true">
    <startEvent id="Start_forecast"><outgoing>Flow_start_evaluation</outgoing></startEvent>
    <task id="Task_evaluation" name="Process and evaluate DMI forecast">
      <incoming>Flow_start_evaluation</incoming>
      <outgoing>Flow_evaluation_category</outgoing>
    </task>
    <task id="Task_category" name="Determine location-specific DMI warning category">
      <incoming>Flow_evaluation_category</incoming>
      <outgoing>Flow_category_wait</outgoing>
    </task>
    <intermediateCatchEvent id="Activity_13pukxc" name="Wait for preparedness decision">
      <incoming>Flow_category_wait</incoming>
      <outgoing>Flow_wait_gateway</outgoing>
      <messageEventDefinition id="Message_preparedness_decision" />
    </intermediateCatchEvent>
    <exclusiveGateway id="Gateway_1gvrtgp" name="New warning episode?"
                      default="Flow_18hv9r2">
      <incoming>Flow_wait_gateway</incoming>
      <outgoing>Flow_18hv9r2</outgoing>
      <outgoing>Flow_warning</outgoing>
    </exclusiveGateway>
    <endEvent id="End_forecast" name="No new episode opened; refresh complete">
      <incoming>Flow_18hv9r2</incoming>
    </endEvent>
    <task id="Task_warning" name="Internal preparedness">
      <incoming>Flow_warning</incoming>
      <outgoing>Flow_warning_end</outgoing>
    </task>
    <endEvent id="End_warning"><incoming>Flow_warning_end</incoming></endEvent>
    <startEvent id="Start_annual">
      <outgoing>Flow_annual_inspection</outgoing>
      <timerEventDefinition />
    </startEvent>
    <task id="Task_annual" name="Yearly dike inspection">
      <incoming>Flow_annual_inspection</incoming>
      <outgoing>Flow_annual_end</outgoing>
    </task>
    <endEvent id="End_annual"><incoming>Flow_annual_end</incoming></endEvent>
    <sequenceFlow id="Flow_start_evaluation"
                  sourceRef="Start_forecast" targetRef="Task_evaluation" />
    <sequenceFlow id="Flow_evaluation_category"
                  sourceRef="Task_evaluation" targetRef="Task_category" />
    <sequenceFlow id="Flow_category_wait"
                  sourceRef="Task_category" targetRef="Activity_13pukxc" />
    <sequenceFlow id="Flow_wait_gateway"
                  sourceRef="Activity_13pukxc" targetRef="Gateway_1gvrtgp" />
    <sequenceFlow id="Flow_18hv9r2"
                  sourceRef="Gateway_1gvrtgp" targetRef="End_forecast" />
    <sequenceFlow id="Flow_warning"
                  sourceRef="Gateway_1gvrtgp" targetRef="Task_warning" />
    <sequenceFlow id="Flow_warning_end"
                  sourceRef="Task_warning" targetRef="End_warning" />
    <sequenceFlow id="Flow_annual_inspection"
                  sourceRef="Start_annual" targetRef="Task_annual" />
    <sequenceFlow id="Flow_annual_end"
                  sourceRef="Task_annual" targetRef="End_annual" />
  </process>
</definitions>
"""
BPMN_WITH_POLICE_CALL_ACTIVITY = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
             xmlns:zeebe="http://camunda.org/schema/zeebe/1.0"
             targetNamespace="urn:test">
  <process id="Process_test" name="Test process" isExecutable="true">
    <startEvent id="Start_test"><outgoing>Flow_start_preparedness</outgoing></startEvent>
    <subProcess id="Subprocess_preparedness" name="Preparedness Escalation">
      <incoming>Flow_start_preparedness</incoming>
      <outgoing>Flow_preparedness_end</outgoing>
      <startEvent id="Start_preparedness">
        <outgoing>Flow_preparedness_operation</outgoing>
      </startEvent>
      <task id="Task_operation" name="Operational preparedness">
        <incoming>Flow_preparedness_operation</incoming>
        <outgoing>Flow_operation_police</outgoing>
      </task>
      <callActivity id="Call_police" name="Police response">
        <extensionElements>
          <zeebe:calledElement processId="Process_police" bindingType="deployment" />
        </extensionElements>
        <incoming>Flow_operation_police</incoming>
        <outgoing>Flow_police_end</outgoing>
      </callActivity>
      <endEvent id="End_preparedness">
        <incoming>Flow_police_end</incoming>
      </endEvent>
      <sequenceFlow id="Flow_preparedness_operation"
                    sourceRef="Start_preparedness" targetRef="Task_operation" />
      <sequenceFlow id="Flow_operation_police"
                    sourceRef="Task_operation" targetRef="Call_police" />
      <sequenceFlow id="Flow_police_end"
                    sourceRef="Call_police" targetRef="End_preparedness" />
    </subProcess>
    <endEvent id="End_test">
      <incoming>Flow_preparedness_end</incoming>
    </endEvent>
    <sequenceFlow id="Flow_start_preparedness"
                  sourceRef="Start_test" targetRef="Subprocess_preparedness" />
    <sequenceFlow id="Flow_preparedness_end"
                  sourceRef="Subprocess_preparedness" targetRef="End_test" />
  </process>
  <process id="Process_police" name="Police response" isExecutable="true">
    <startEvent id="Start_police"><outgoing>Flow_police_notify</outgoing></startEvent>
    <task id="Task_police_notify" name="Police notified">
      <incoming>Flow_police_notify</incoming>
      <outgoing>Flow_police_mobilize</outgoing>
    </task>
    <task id="Task_police_mobilize" name="Police mobilized">
      <incoming>Flow_police_mobilize</incoming>
      <outgoing>Flow_police_evacuate</outgoing>
    </task>
    <task id="Task_police_evacuate" name="Citizen evacuation">
      <incoming>Flow_police_evacuate</incoming>
      <outgoing>Flow_police_done</outgoing>
    </task>
    <endEvent id="End_police"><incoming>Flow_police_done</incoming></endEvent>
    <sequenceFlow id="Flow_police_notify"
                  sourceRef="Start_police" targetRef="Task_police_notify" />
    <sequenceFlow id="Flow_police_mobilize"
                  sourceRef="Task_police_notify" targetRef="Task_police_mobilize" />
    <sequenceFlow id="Flow_police_evacuate"
                  sourceRef="Task_police_mobilize" targetRef="Task_police_evacuate" />
    <sequenceFlow id="Flow_police_done"
                  sourceRef="Task_police_evacuate" targetRef="End_police" />
  </process>
</definitions>
"""
BPMN_WITH_FORECAST_TASKS = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
             targetNamespace="urn:test">
  <process id="Process_test" name="Test process" isExecutable="true">
    <startEvent id="Start_test"><outgoing>Flow_start_forecast</outgoing></startEvent>
    <task id="Task_forecast" name="Process and evaluate DMI forecast">
      <incoming>Flow_start_forecast</incoming>
      <outgoing>Flow_forecast_category</outgoing>
    </task>
    <task id="Task_category" name="Determine location-specific DMI warning category">
      <incoming>Flow_forecast_category</incoming>
      <outgoing>Flow_category_review</outgoing>
    </task>
    <task id="Task_review" name="Review request">
      <incoming>Flow_category_review</incoming>
      <outgoing>Flow_review_end</outgoing>
    </task>
    <endEvent id="End_test"><incoming>Flow_review_end</incoming></endEvent>
    <sequenceFlow id="Flow_start_forecast"
                  sourceRef="Start_test" targetRef="Task_forecast" />
    <sequenceFlow id="Flow_forecast_category"
                  sourceRef="Task_forecast" targetRef="Task_category" />
    <sequenceFlow id="Flow_category_review"
                  sourceRef="Task_category" targetRef="Task_review" />
    <sequenceFlow id="Flow_review_end"
                  sourceRef="Task_review" targetRef="End_test" />
  </process>
</definitions>
"""
BPMN_WITH_SUBPROCESS = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
             targetNamespace="urn:test">
  <process id="Process_test" name="Test process" isExecutable="true">
    <startEvent id="Start_test"><outgoing>Flow_start_forecast</outgoing></startEvent>
    <task id="Task_forecast" name="Forecast evaluation">
      <incoming>Flow_start_forecast</incoming>
      <outgoing>Flow_forecast_preparedness</outgoing>
    </task>
    <subProcess id="Subprocess_preparedness" name="Preparedness Escalation">
      <incoming>Flow_forecast_preparedness</incoming>
      <outgoing>Flow_preparedness_end</outgoing>
      <startEvent id="Start_preparedness">
        <outgoing>Flow_preparedness_review</outgoing>
      </startEvent>
      <task id="Task_review" name="Review request">
        <incoming>Flow_preparedness_review</incoming>
        <outgoing>Flow_review_end</outgoing>
      </task>
      <endEvent id="End_preparedness">
        <incoming>Flow_review_end</incoming>
      </endEvent>
      <sequenceFlow id="Flow_preparedness_review"
                    sourceRef="Start_preparedness" targetRef="Task_review" />
      <sequenceFlow id="Flow_review_end"
                    sourceRef="Task_review" targetRef="End_preparedness" />
    </subProcess>
    <endEvent id="End_test"><incoming>Flow_preparedness_end</incoming></endEvent>
    <sequenceFlow id="Flow_start_forecast"
                  sourceRef="Start_test" targetRef="Task_forecast" />
    <sequenceFlow id="Flow_forecast_preparedness"
                  sourceRef="Task_forecast" targetRef="Subprocess_preparedness" />
    <sequenceFlow id="Flow_preparedness_end"
                  sourceRef="Subprocess_preparedness" targetRef="End_test" />
  </process>
</definitions>
"""


@pytest.fixture
def conformance_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    log_root = tmp_path / "logs"
    model_root = tmp_path / "models"
    model_root.mkdir()
    (model_root / "test.bpmn").write_text(BPMN_MODEL, encoding="utf-8")
    monkeypatch.setenv("EVENT_LOG_ROOT", str(log_root))
    monkeypatch.setenv("POESS_APPLICATION_VERSION", "test-version")
    monkeypatch.setenv("BPMN_MODEL_ROOT", str(model_root))
    for path in (PROJECT_ROOT, SERVICE_DIR):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))

    spec = importlib.util.spec_from_file_location("conformance_test_app", APP_PATH)
    assert spec is not None and spec.loader is not None
    app_module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = app_module
    spec.loader.exec_module(app_module)
    return app_module.app.test_client(), app_module


def _post_activity(
    client,
    case_id: str,
    activity: str,
    *,
    role: str = "test",
    payload: dict[str, object] | None = None,
) -> None:
    event: dict[str, object] = {
        "event": activity,
        "process_engine": "BPMN",
        "case_id": case_id,
        "timestamp": "2026-11-29T10:00:00+00:00",
        "role": role,
    }
    if payload is not None:
        event["payload"] = payload
    response = client.post(
        "/log",
        json=event,
    )
    assert response.status_code == 200


def _seal_trace(
    client,
    app_module,
    case_id: str,
    *,
    process_state: str = "COMPLETED",
    model_file: str = "test.bpmn",
    process_definition_id: str = "Process_test",
) -> None:
    model_path = app_module.BPMN_MODEL_ROOT / model_file
    response = client.post(
        f"/traces/bpmn/{case_id}/seal",
        json={
            "process_instance_key": f"process-{case_id}",
            "process_definition_id": process_definition_id,
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
            "process_state": process_state,
            "completed_at": "2026-11-29T10:01:00+00:00",
        },
    )
    assert response.status_code == 200


def test_bpmn_conformance_ui_lists_scopes_and_cases(conformance_client):
    client, app_module = conformance_client
    _post_activity(client, "case-1", "Review request")

    landing = client.get("/conformance")
    page = client.get("/conformance/bpmn")
    dcr_page = client.get("/conformance/dcr")
    cases = client.get(
        "/conformance/cases",
        query_string={"log_file": app_module.xes_file_path("bpmn").name},
    )

    assert landing.status_code == 200
    assert b"/conformance/bpmn" in landing.data
    assert b"/conformance/dcr" in landing.data
    assert b"BPMN conformance" in landing.data
    assert b"DCR conformance" in landing.data
    assert page.status_code == 200
    assert b"Test process" in page.data
    assert dcr_page.status_code == 200
    assert b"DCR conformance check" in dcr_page.data
    assert b"DCR XES log" in dcr_page.data
    assert b"activity_mapping" not in page.data
    assert b"event-name mapping" not in page.data
    assert b'id="case-preview-section"' not in page.data
    assert b'id="case_ids"' in page.data
    assert b'id="case-status"' in page.data
    assert cases.status_code == 200
    assert cases.json["cases"][0]["case_id"] == "case-1"
    assert cases.json["cases"][0]["events"] == ["Review request"]
    assert cases.json["cases"][0]["state"] == "active"


def test_bpmn_conformance_requires_a_terminal_sealed_trace(conformance_client):
    client, app_module = conformance_client
    _post_activity(client, "case-active", "Review request")
    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
            "case_id": "case-active",
        },
    )

    assert response.status_code == 400
    assert b"not a terminal, sealed BPMN trace yet" in response.data


def test_bpmn_conformance_run_persists_report(conformance_client):
    client, app_module = conformance_client
    _post_activity(client, "case-good", "Review request")
    _post_activity(client, "case-bad", "Unmapped activity")
    _post_activity(client, "case-active", "Review request")
    _seal_trace(client, app_module, "case-good")
    _seal_trace(client, app_module, "case-bad")
    model_scope = json.dumps(["test.bpmn", "Process_test", "Process_test"])

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": model_scope,
        },
    )

    body = response.get_data(as_text=True)
    report_match = re.search(r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})", body)
    assert response.status_code == 200
    assert report_match is not None
    assert "SHA-256" not in body

    report_id = report_match.group(1)
    report_dir = app_module.LOG_ROOT / "reports" / "bpmn" / report_id
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    downloaded_report = client.get(f"/conformance/reports/{report_id}/data")

    assert report["summary"]["counts"]["traces_selected"] == 2
    assert report["summary"]["counts"]["traces_in_log"] == 3
    assert report["summary"]["counts"]["traces_not_sealed"] == 1
    assert report["summary"]["counts"]["traces_not_completed"] == 1
    assert report["summary"]["counts"]["conformant"] == 1
    assert report["summary"]["counts"]["non_conformant"] == 1
    assert (
        report["summary"]["average_conformance_score"]
        == report["summary"]["average_trace_fitness"]
    )
    assert "conformance_rate" not in report["summary"]
    assert "Average conformance score" in body
    assert "Conformance rate" not in body
    assert '<details class="case">' in body
    assert "<summary><code>case-good</code>" in body
    assert "<summary><code>case-bad</code>" in body
    unmapped_trace = next(
        trace for trace in report["traces"] if trace["case_id"] == "case-bad"
    )
    assert unmapped_trace["unmapped_activities"] == ["Unmapped activity"]
    assert unmapped_trace["process_outcome"] == "COMPLETED"
    assert unmapped_trace["episode_state"] == "unknown"
    assert unmapped_trace["episode_closed"] is None
    assert "xes_sha256" not in report["summary"]["source"]
    assert "model_sha256" not in report["summary"]["source"]
    assert "sha256" not in json.dumps(report).lower()
    assert report["report_path"] == str(report_dir)
    assert downloaded_report.status_code == 200
    assert downloaded_report.json["report_id"] == report_id
    assert "sha256" not in json.dumps(downloaded_report.json).lower()
    assert "attachment" in downloaded_report.headers["Content-Disposition"]
    assert len(report["traces"]) == 2


def test_dmi_forecast_replay_excludes_timer_start_branch_only_for_dmi_trace(
    conformance_client,
):
    client, app_module = conformance_client
    model_file = "Disaster_Attention_Protocol_camunda.bpmn"
    process_id = "Process_0q7dfku"
    (app_module.BPMN_MODEL_ROOT / model_file).write_text(
        BPMN_WITH_TIMER_START_BRANCH,
        encoding="utf-8",
    )
    _post_activity(
        client,
        "case-dmi",
        "Process and evaluate DMI forecast",
        payload={"origin": "dmi"},
    )
    _post_activity(
        client,
        "case-dmi",
        "Determine location-specific DMI warning category",
        payload={"origin": "dmi", "dmi_warning_category": "NONE"},
    )
    _seal_trace(
        client,
        app_module,
        "case-dmi",
        model_file=model_file,
        process_definition_id=process_id,
    )
    _post_activity(client, "case-annual", "Yearly dike inspection")
    _seal_trace(
        client,
        app_module,
        "case-annual",
        model_file=model_file,
        process_definition_id=process_id,
    )
    for activity, payload in (
        ("Process and evaluate DMI forecast", {"origin": "dmi"}),
        (
            "Determine location-specific DMI warning category",
            {"origin": "dmi", "dmi_warning_category": "CATEGORY_1"},
        ),
        ("Internal preparedness", {}),
    ):
        _post_activity(client, "case-warning", activity, payload=payload)
    _seal_trace(
        client,
        app_module,
        "case-warning",
        model_file=model_file,
        process_definition_id=process_id,
    )

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                [model_file, process_id, process_id]
            ),
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_path = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
        / "report.json"
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    dmi_trace = next(trace for trace in report["traces"] if trace["case_id"] == "case-dmi")
    warning_trace = next(
        trace for trace in report["traces"] if trace["case_id"] == "case-warning"
    )
    annual_trace = next(
        trace for trace in report["traces"] if trace["case_id"] == "case-annual"
    )

    assert dmi_trace["status"] == "conformant"
    assert dmi_trace["missing_tokens"] == 0
    assert dmi_trace["remaining_tokens"] == 0
    assert dmi_trace["replay_adjustments"] == [
        "Excluded timer-start branch activities: Yearly dike inspection",
        "Bridged unlogged message events: Wait for preparedness decision",
        "Selected the default route for dmi_warning_category=NONE.",
    ]
    assert warning_trace["status"] == "conformant"
    assert warning_trace["missing_tokens"] == 0
    assert warning_trace["remaining_tokens"] == 0
    assert warning_trace["replay_adjustments"] == [
        "Excluded timer-start branch activities: Yearly dike inspection",
        "Bridged unlogged message events: Wait for preparedness decision",
    ]
    assert "replay_adjustments" not in annual_trace
    assert any(
        "Trace-specific replay normalization was applied" in note
        for note in report["summary"]["notes"]
    )


def test_bpmn_conformance_replays_completed_lifecycle_once(conformance_client):
    client, app_module = conformance_client
    _post_activity(
        client,
        "case-lifecycle",
        "Review request",
        payload={"lifecycle": "started", "refresh_id": "refresh-1"},
    )
    _post_activity(
        client,
        "case-lifecycle",
        "Review request",
        payload={"lifecycle": "complete", "refresh_id": "refresh-1"},
    )
    _post_activity(
        client,
        "case-lifecycle",
        "DMI forecast refresh received",
        role="DMI",
        payload={"event_type": "refresh_received"},
    )
    _post_activity(
        client,
        "case-lifecycle",
        "DMI forecast submitted to Siddhi",
        role="communication",
        payload={"event_type": "forecast_submitted"},
    )
    _post_activity(
        client,
        "case-lifecycle",
        "Police notified",
        role="police",
    )
    _seal_trace(client, app_module, "case-lifecycle")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
            "case_id": "case-lifecycle",
        },
    )
    assert response.status_code == 200
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    trace = json.loads(
        (report_dir / "report.json").read_text(encoding="utf-8")
    )["traces"][0]

    assert trace["status"] == "conformant"
    assert trace["activities"] == ["Review request"]
    assert trace["ignored_lifecycle_events"] == ["Review request"]
    assert trace["ignored_audit_events"] == [
        "DMI forecast refresh received",
        "DMI forecast submitted to Siddhi",
    ]
    assert trace["out_of_scope_events"] == ["Police notified"]
    assert trace["unmapped_activities"] == []


def test_parent_replay_ignores_called_police_actions_without_aggregate_event(
    conformance_client,
):
    client, app_module = conformance_client
    (app_module.BPMN_MODEL_ROOT / "test.bpmn").write_text(
        BPMN_WITH_POLICE_CALL_ACTIVITY,
        encoding="utf-8",
    )
    _post_activity(
        client,
        "case-police-call",
        "Operational preparedness",
    )
    _post_activity(
        client,
        "case-police-call",
        "Police notified",
        role="police",
        payload={"trace_class": "out_of_scope"},
    )
    _post_activity(
        client,
        "case-police-call",
        "Police mobilized",
        role="police",
        payload={"trace_class": "out_of_scope"},
    )
    _post_activity(
        client,
        "case-police-call",
        "Citizen evacuation",
        role="police",
        payload={"trace_class": "out_of_scope"},
    )
    _seal_trace(client, app_module, "case-police-call")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
            "case_id": "case-police-call",
        },
    )
    assert response.status_code == 200
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    trace = json.loads(
        (report_dir / "report.json").read_text(encoding="utf-8")
    )["traces"][0]

    assert trace["status"] == "conformant"
    assert trace["activities"] == ["Operational preparedness"]
    assert trace["out_of_scope_events"] == [
        "Citizen evacuation",
        "Police mobilized",
        "Police notified",
    ]


def test_parent_scope_replays_simulation_traces_and_ignores_shared_refresh_events(
    conformance_client,
):
    client, app_module = conformance_client
    model_path = app_module.BPMN_MODEL_ROOT / "test.bpmn"
    model_path.write_text(BPMN_WITH_FORECAST_TASKS, encoding="utf-8")

    simulation_events = [
        (
            "Process and evaluate DMI forecast",
            "simulation-parent",
            "simulation",
            "parent",
        ),
        (
            "Determine location-specific DMI warning category",
            "simulation-parent",
            "simulation",
            "parent",
        ),
        (
            "Process and evaluate DMI forecast",
            "simulation-state",
            "simulation",
            "shared",
        ),
        (
            "Determine location-specific DMI warning category",
            "simulation-state",
            "simulation",
            "shared",
        ),
    ]
    for event_name, refresh_id, origin, process_mode in simulation_events:
        _post_activity(
            client,
            "case-simulation",
            event_name,
            payload={
                "lifecycle": "complete",
                "refresh_id": refresh_id,
                "origin": origin,
                "process_mode": process_mode,
            },
        )
    _post_activity(client, "case-simulation", "Review request")
    _seal_trace(client, app_module, "case-simulation")

    for event_name in (
        "Process and evaluate DMI forecast",
        "Determine location-specific DMI warning category",
    ):
        _post_activity(
            client,
            "case-dmi",
            event_name,
            payload={
                "lifecycle": "complete",
                "refresh_id": "dmi-parent",
                "origin": "dmi",
                "process_mode": "parent",
            },
        )
    _post_activity(client, "case-dmi", "Review request")
    _seal_trace(client, app_module, "case-dmi")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    simulation_trace = next(
        trace for trace in report["traces"] if trace["case_id"] == "case-simulation"
    )
    dmi_trace = next(
        trace for trace in report["traces"] if trace["case_id"] == "case-dmi"
    )

    assert simulation_trace["status"] == "conformant"
    assert simulation_trace["activities"] == [
        "Process and evaluate DMI forecast",
        "Determine location-specific DMI warning category",
        "Review request",
    ]
    assert len(simulation_trace["ignored_simulation_events"]) == 2
    assert all(
        event["process_mode"] == "shared"
        for event in simulation_trace["ignored_simulation_events"]
    )
    assert dmi_trace["status"] == "conformant"
    assert dmi_trace["activities"] == [
        "Process and evaluate DMI forecast",
        "Determine location-specific DMI warning category",
        "Review request",
    ]
    assert dmi_trace["ignored_simulation_events"] == []
    assert report["summary"]["counts"]["traces_simulation_excluded"] == 0
    assert report["summary"]["counts"]["traces_not_evaluated"] == 0
    assert "case-simulation" in response.get_data(as_text=True)
    assert "case-simulation —" not in response.get_data(as_text=True)


def test_subprocess_scope_excludes_other_known_process_activities(conformance_client):
    client, app_module = conformance_client
    model_path = app_module.BPMN_MODEL_ROOT / "test.bpmn"
    model_path.write_text(BPMN_WITH_SUBPROCESS, encoding="utf-8")
    _post_activity(client, "case-subprocess", "Forecast evaluation")
    _post_activity(
        client,
        "case-subprocess",
        "Review request",
        payload={
            "lifecycle": "complete",
            "origin": "simulation",
            "process_mode": "parent",
        },
    )
    _seal_trace(client, app_module, "case-subprocess")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Subprocess_preparedness"]
            ),
            "case_id": "case-subprocess",
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    trace = report["traces"][0]

    assert trace["status"] == "conformant"
    assert trace["activities"] == ["Review request"]
    assert trace["out_of_scope_events"] == ["Forecast evaluation"]
    assert trace["unmapped_activities"] == []


def test_subprocess_scope_marks_traces_without_in_scope_activities_not_evaluated(
    conformance_client,
):
    client, app_module = conformance_client
    model_path = app_module.BPMN_MODEL_ROOT / "test.bpmn"
    model_path.write_text(BPMN_WITH_SUBPROCESS, encoding="utf-8")
    _post_activity(client, "case-outside-only", "Forecast evaluation")
    _seal_trace(client, app_module, "case-outside-only")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Subprocess_preparedness"]
            ),
            "case_id": "case-outside-only",
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    trace = report["traces"][0]

    assert trace["status"] == "not_evaluated"
    assert trace["out_of_scope_events"] == ["Forecast evaluation"]
    assert report["summary"]["counts"]["traces_evaluated"] == 0
    assert report["summary"]["counts"]["traces_not_evaluated"] == 1
    assert report["summary"]["average_conformance_score"] is None
    assert report["summary"]["average_trace_fitness"] is None


def test_bpmn_conformance_does_not_accept_unpaired_activity_start(conformance_client):
    client, app_module = conformance_client
    _post_activity(
        client,
        "case-unpaired-start",
        "Review request",
        payload={"lifecycle": "started", "refresh_id": "refresh-1"},
    )
    _seal_trace(client, app_module, "case-unpaired-start")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
            "case_id": "case-unpaired-start",
        },
    )
    assert response.status_code == 200
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    trace = json.loads(
        (report_dir / "report.json").read_text(encoding="utf-8")
    )["traces"][0]

    assert trace["status"] == "non_conformant"
    assert trace["incomplete_activity_lifecycles"] == ["Review request"]


def test_bpmn_conformance_classifies_explicit_trace_events(conformance_client):
    client, app_module = conformance_client
    _post_activity(
        client,
        "case-classes",
        "Episode opened",
        payload={
            "trace_class": "audit",
            "event_type": "episode_transition",
            "transition": "opened",
        },
    )
    _post_activity(
        client,
        "case-classes",
        "DMI forecast submitted to Siddhi",
        payload={"trace_class": "activity"},
    )
    _post_activity(
        client,
        "case-classes",
        "Unmapped declared activity",
        payload={"trace_class": "activity"},
    )
    _post_activity(
        client,
        "case-classes",
        "Police notified",
        role="police",
        payload={"trace_class": "out_of_scope"},
    )
    _seal_trace(client, app_module, "case-classes")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
            "case_id": "case-classes",
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    trace = json.loads(
        (report_dir / "report.json").read_text(encoding="utf-8")
    )["traces"][0]

    assert trace["ignored_audit_events"] == ["Episode opened"]
    assert trace["out_of_scope_events"] == ["Police notified"]
    assert trace["unmapped_activities"] == [
        "DMI forecast submitted to Siddhi",
        "Unmapped declared activity",
    ]
    assert trace["episode_state"] == "open"


def test_bpmn_conformance_recognizes_episode_closure_metadata(conformance_client):
    client, app_module = conformance_client
    _post_activity(client, "case-closed", "Review request")
    _post_activity(
        client,
        "case-closed",
        "Preparedness episode closed",
        payload={"event_type": "episode_cleared"},
    )
    _seal_trace(client, app_module, "case-closed")

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
            "case_id": "case-closed",
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    trace = json.loads(
        (report_dir / "report.json").read_text(encoding="utf-8")
    )["traces"][0]

    assert trace["episode_state"] == "closed"
    assert trace["episode_closed"] is True
    assert trace["activities"] == ["Review request"]
    assert trace["ignored_audit_events"] == ["Preparedness episode closed"]
    assert trace["unmapped_activities"] == []


def test_bpmn_conformance_reports_terminated_traces_without_replay(
    conformance_client,
):
    client, app_module = conformance_client
    _post_activity(client, "case-terminated", "Review request")
    _seal_trace(
        client,
        app_module,
        "case-terminated",
        process_state="TERMINATED",
    )

    response = client.post(
        "/conformance/run",
        data={
            "log_file": app_module.xes_file_path("bpmn").name,
            "model_scope": json.dumps(
                ["test.bpmn", "Process_test", "Process_test"]
            ),
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "bpmn"
        / report_match.group(1)
    )
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    trace = report["traces"][0]

    assert report["summary"]["counts"]["traces_selected"] == 1
    assert report["summary"]["counts"]["traces_terminated"] == 1
    assert report["summary"]["counts"]["traces_evaluated"] == 0
    assert report["summary"]["counts"]["traces_not_evaluated"] == 1
    assert trace["status"] == "not_evaluated"
    assert trace["process_outcome"] == "TERMINATED"
    assert trace["episode_state"] == "unknown"


def _post_dcr_event(
    client,
    case_id: str,
    event_name: str,
    *,
    timestamp: str = "2026-11-29T10:00:00+00:00",
    payload: dict[str, object] | None = None,
) -> None:
    event: dict[str, object] = {
        "event": event_name,
        "process_engine": "DCR",
        "case_id": case_id,
        "timestamp": timestamp,
        "role": "system",
    }
    if payload is not None:
        event["payload"] = payload
    response = client.post(
        "/log",
        json=event,
    )
    assert response.status_code == 200


def test_dcr_conformance_ui_lists_logs_and_cases(conformance_client):
    client, app_module = conformance_client
    _post_dcr_event(client, "station-123", "WaterLevelObserved", payload={"station_id": "123"})

    page = client.get("/conformance/dcr")
    cases = client.get(
        "/conformance/cases/dcr",
        query_string={"log_file": app_module.xes_file_path("dcr").name},
    )

    assert page.status_code == 200
    assert b"DCR conformance check" in page.data
    assert b"DCR XES log" in page.data
    assert cases.status_code == 200
    assert cases.json["cases"][0]["case_id"] == "station-123"
    assert cases.json["cases"][0]["events"] == ["WaterLevelObserved"]


def test_dcr_conformance_replays_and_cleans_up(conformance_client, monkeypatch):
    client, app_module = conformance_client
    from event_logs_service.conformance import dcr_adapter

    class Response:
        def __init__(self, value):
            self.value = value
        def json(self):
            return self.value
        def raise_for_status(self):
            pass

    calls = []
    def post(url, json, timeout):
        calls.append(("post", url, json))
        return Response({"name": json["reference_name"]} if url.endswith("/simulations") else {})
    def get(url, timeout):
        if url.endswith("/graphs"):
            return Response({"P3-Naive": {}})
        return Response(
            [{"event": {"id": "A3"}}, {"event": {"id": "A4"}}]
            if url.endswith("/available") else {"status": "finished"}
        )
    def delete(url, timeout):
        calls.append(("delete", url))
        return Response({})
    monkeypatch.setattr(dcr_adapter.requests, "post", post)
    monkeypatch.setattr(dcr_adapter.requests, "get", get)
    monkeypatch.setattr(dcr_adapter.requests, "delete", delete)
    _post_dcr_event(client, "case-replay", "DCR Case Started")
    _post_dcr_event(client, "case-replay", "High water", timestamp="2026-11-29T10:01:00+00:00", payload={"executed_event_id": "A3"})
    _post_dcr_event(client, "case-replay", "Peak", timestamp="2026-11-29T10:02:00+00:00", payload={"executed_event_id": "A4"})
    _post_dcr_event(client, "case-replay", "DCR Case Finished", timestamp="2026-11-29T10:03:00+00:00")

    response = client.post(
        "/conformance/run/dcr",
        data={
            "log_file": app_module.xes_file_path("dcr").name,
            "case_id": "case-replay",
            "graph_title": "P3-Naive",
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "dcr"
        / report_match.group(1)
    )
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    trace = report["traces"][0]

    assert report["summary"]["engine"] == "DCR"
    assert report["summary"]["counts"]["traces_selected"] == 1
    assert report["summary"]["counts"]["traces_evaluated"] == 1
    assert trace["status"] == "conformant"
    assert trace["activities"] == ["A3", "A4"]
    assert trace["activity_details"] == [
        {"id": "A3", "name": "High water"},
        {"id": "A4", "name": "Peak"},
    ]
    assert b"High water" in response.data
    assert b"Peak" in response.data
    assert [call[2]["event_ids"] for call in calls if call[0] == "post" and call[1].endswith("/events")] == [["A3"], ["A4"]]
    assert calls[-1][0] == "delete"
    saved = client.get(f"/conformance/reports/{report_match.group(1)}")
    assert saved.status_code == 200
    assert b"High water" in saved.data
    assert saved.data.index(b"High water") < saved.data.index(b"Peak")

    del trace["activity_details"]
    (report_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
    old_report = client.get(f"/conformance/reports/{report_match.group(1)}")
    assert old_report.status_code == 200
    assert b"Activity name unavailable in this saved report" in old_report.data
    assert b"A3" in old_report.data


def test_dcr_conformance_rejects_disabled_event_and_cleans_up(conformance_client, monkeypatch):
    client, app_module = conformance_client
    from event_logs_service.conformance import dcr_adapter
    from unittest.mock import Mock

    created = Mock()
    created.json.side_effect = lambda: {"name": created_name[0]}
    created_name = []
    def post(url, json, timeout):
        created_name.append(json["reference_name"])
        return created
    available = Mock()
    available.json.return_value = [{"event": {"id": "A3"}}]
    graphs = Mock()
    graphs.json.return_value = {"P3-Naive": {}}
    cleanup = Mock()
    monkeypatch.setattr(dcr_adapter.requests, "post", post)
    monkeypatch.setattr(
        dcr_adapter.requests,
        "get",
        lambda url, *args, **kwargs: graphs if url.endswith("/graphs") else available,
    )
    monkeypatch.setattr(dcr_adapter.requests, "delete", cleanup)
    _post_dcr_event(client, "case-disabled", "DCR Case Started")
    _post_dcr_event(client, "case-disabled", "Peak", timestamp="2026-11-29T10:01:00+00:00", payload={"executed_event_id": "A4"})
    _post_dcr_event(client, "case-disabled", "DCR Case Finished", timestamp="2026-11-29T10:02:00+00:00")

    response = client.post(
        "/conformance/run/dcr",
        data={
            "log_file": app_module.xes_file_path("dcr").name,
            "case_id": "case-disabled",
            "graph_title": "P3-Naive",
        },
    )
    report_match = re.search(
        r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})",
        response.get_data(as_text=True),
    )
    assert response.status_code == 200
    assert report_match is not None
    report_dir = (
        app_module.LOG_ROOT
        / "reports"
        / "dcr"
        / report_match.group(1)
    )
    report = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    trace = report["traces"][0]

    assert report["summary"]["engine"] == "DCR"
    assert trace["status"] == "non_conformant"
    assert "A4" in trace["reason"]
    assert b"Peak" in response.data
    assert b"Enabled at failure:" in response.data
    cleanup.assert_called_once()


def test_dcr_monitoring_trace_is_not_evaluated(conformance_client):
    client, app_module = conformance_client
    _post_dcr_event(client, "monitoring", "WaterLevelObserved")
    response = client.post("/conformance/run/dcr", data={
        "log_file": app_module.xes_file_path("dcr").name,
        "case_id": "monitoring", "graph_title": "P3-Naive",
    })
    assert response.status_code == 200
    assert b"not evaluated" in response.data


def test_dcr_replay_cleans_up_on_service_error(conformance_client, monkeypatch):
    client, app_module = conformance_client
    from event_logs_service.conformance import dcr_adapter
    from unittest.mock import Mock

    created = Mock()
    def create(url, json, timeout):
        created.json.return_value = {"name": json["reference_name"]}
        return created
    graphs = Mock()
    graphs.json.return_value = {"P3-Naive": {}}
    cleanup = Mock()
    monkeypatch.setattr(dcr_adapter.requests, "post", create)
    def get(url, *args, **kwargs):
        if url.endswith("/graphs"):
            return graphs
        raise dcr_adapter.requests.ConnectionError("down")
    monkeypatch.setattr(dcr_adapter.requests, "get", get)
    monkeypatch.setattr(dcr_adapter.requests, "delete", cleanup)
    _post_dcr_event(client, "case-error", "DCR Case Started")
    _post_dcr_event(client, "case-error", "High water", timestamp="2026-11-29T10:01:00+00:00", payload={"executed_event_id": "A3"})
    _post_dcr_event(client, "case-error", "DCR Case Finished", timestamp="2026-11-29T10:02:00+00:00")
    response = client.post("/conformance/run/dcr", data={
        "log_file": app_module.xes_file_path("dcr").name,
        "case_id": "case-error", "graph_title": "P3-Naive",
    })
    assert response.status_code == 400
    assert b"Replay failed" in response.data
    cleanup.assert_called_once()


def test_dcr_replay_ignores_identical_retry_records(conformance_client, monkeypatch):
    client, app_module = conformance_client
    from event_logs_service.conformance import dcr_adapter
    from unittest.mock import Mock

    created = Mock()
    executed = []
    def post(url, json, timeout):
        if url.endswith("/simulations"):
            created.json.return_value = {"name": json["reference_name"]}
        else:
            executed.extend(json["event_ids"])
        return created
    response = Mock()
    response.json.side_effect = lambda: [{"event": {"id": "A3"}}] if not executed else {"status": "finished"}
    graphs = Mock()
    graphs.json.return_value = {"P3-Naive": {}}
    monkeypatch.setattr(dcr_adapter.requests, "post", post)
    monkeypatch.setattr(
        dcr_adapter.requests,
        "get",
        lambda url, *args, **kwargs: graphs if url.endswith("/graphs") else response,
    )
    monkeypatch.setattr(dcr_adapter.requests, "delete", Mock())
    _post_dcr_event(client, "case-retry", "DCR Case Started")
    for _ in range(2):
        _post_dcr_event(client, "case-retry", "High water", timestamp="2026-11-29T10:01:00+00:00", payload={"executed_event_id": "A3"})
    _post_dcr_event(client, "case-retry", "DCR Case Finished", timestamp="2026-11-29T10:02:00+00:00")
    result = client.post("/conformance/run/dcr", data={
        "log_file": app_module.xes_file_path("dcr").name,
        "case_id": "case-retry", "graph_title": "P3-Naive",
    })
    assert result.status_code == 200
    assert executed == ["A3"]
    assert b"Identical retry records ignored: 1" in result.data
    assert result.data.count(b"High water") == 1
