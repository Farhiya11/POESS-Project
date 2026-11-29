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
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)


@pytest.fixture
def conformance_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    log_root = tmp_path / "logs"
    model_root = tmp_path / "models"
    model_root.mkdir()
    (model_root / "test.bpmn").write_text(BPMN_MODEL, encoding="utf-8")
    monkeypatch.setenv("EVENT_LOG_ROOT", str(log_root))
<<<<<<< HEAD
    monkeypatch.setenv("POESS_APPLICATION_VERSION", "test-version")
=======
    monkeypatch.setenv("EVENT_LOG_CONTAINER_VERSION", "test-version")
>>>>>>> 3b72730 (Add event log service components and update project structure)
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


<<<<<<< HEAD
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
=======
def _post_activity(client, case_id: str, activity: str) -> None:
    response = client.post(
        "/log",
        json={
            "event": activity,
            "process_engine": "BPMN",
            "case_id": case_id,
            "timestamp": "2026-11-29T10:00:00+00:00",
            "role": "test",
        },
>>>>>>> 3b72730 (Add event log service components and update project structure)
    )
    assert response.status_code == 200


<<<<<<< HEAD
def _seal_trace(
    client, app_module, case_id: str, *, process_state: str = "COMPLETED"
) -> None:
=======
def _seal_trace(client, app_module, case_id: str) -> None:
>>>>>>> 3b72730 (Add event log service components and update project structure)
    model_path = app_module.BPMN_MODEL_ROOT / "test.bpmn"
    response = client.post(
        f"/traces/bpmn/{case_id}/seal",
        json={
            "process_instance_key": f"process-{case_id}",
            "process_definition_id": "Process_test",
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
<<<<<<< HEAD
            "process_state": process_state,
=======
            "process_state": "COMPLETED",
>>>>>>> 3b72730 (Add event log service components and update project structure)
            "completed_at": "2026-11-29T10:01:00+00:00",
        },
    )
    assert response.status_code == 200


def test_bpmn_conformance_ui_lists_scopes_and_cases(conformance_client):
    client, app_module = conformance_client
    _post_activity(client, "case-1", "Review request")

<<<<<<< HEAD
    landing = client.get("/conformance")
    page = client.get("/conformance/bpmn")
    dcr_page = client.get("/conformance/dcr")
=======
    page = client.get("/conformance")
>>>>>>> 3b72730 (Add event log service components and update project structure)
    cases = client.get(
        "/conformance/cases",
        query_string={"log_file": app_module.xes_file_path("bpmn").name},
    )

<<<<<<< HEAD
    assert landing.status_code == 200
    assert b"/conformance/bpmn" in landing.data
    assert b"/conformance/dcr" in landing.data
    assert b"BPMN conformance" in landing.data
    assert b"DCR conformance" in landing.data
    assert page.status_code == 200
    assert b"Test process" in page.data
    assert dcr_page.status_code == 200
    assert b"coming soon" in dcr_page.data.lower()
    assert b"activity_mapping" not in page.data
    assert b"event-name mapping" not in page.data
    assert b'id="case-preview-section"' not in page.data
    assert b'id="case_ids"' in page.data
    assert b'id="case-status"' in page.data
    assert cases.status_code == 200
    assert cases.json["cases"][0]["case_id"] == "case-1"
    assert cases.json["cases"][0]["events"] == ["Review request"]
    assert cases.json["cases"][0]["state"] == "active"


<<<<<<< HEAD
def test_bpmn_conformance_requires_a_terminal_sealed_trace(conformance_client):
=======
def test_bpmn_conformance_requires_a_completed_sealed_trace(conformance_client):
>>>>>>> 3b72730 (Add event log service components and update project structure)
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
<<<<<<< HEAD
=======
            "activity_mapping": "{}",
>>>>>>> 3b72730 (Add event log service components and update project structure)
        },
    )

    assert response.status_code == 400
<<<<<<< HEAD
    assert b"not a terminal, sealed BPMN trace yet" in response.data
=======
    assert b"not a completed, sealed BPMN trace yet" in response.data
>>>>>>> 3b72730 (Add event log service components and update project structure)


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
<<<<<<< HEAD
=======
            "activity_mapping": "{}",
>>>>>>> 3b72730 (Add event log service components and update project structure)
        },
    )

    body = response.get_data(as_text=True)
    report_match = re.search(r"/conformance/reports/([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})", body)
    assert response.status_code == 200
    assert report_match is not None
<<<<<<< HEAD
    assert "SHA-256" not in body
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)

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
<<<<<<< HEAD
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


def test_parent_scope_excludes_simulation_traces_but_keeps_dmi_traces(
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

    assert simulation_trace["status"] == "not_evaluated"
    assert simulation_trace["reason_code"] == "simulation_parent_scope"
    assert simulation_trace["activities"] == []
    assert dmi_trace["status"] == "conformant"
    assert dmi_trace["activities"] == [
        "Process and evaluate DMI forecast",
        "Determine location-specific DMI warning category",
        "Review request",
    ]
    assert dmi_trace["ignored_simulation_events"] == []
    assert report["summary"]["counts"]["traces_simulation_excluded"] == 1
    assert report["summary"]["counts"]["traces_not_evaluated"] == 1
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
=======
    assert report["report_path"] == str(report_dir)
    assert downloaded_report.status_code == 200
    assert downloaded_report.json["report_id"] == report_id
    assert "sha256" not in json.dumps(downloaded_report.json).lower()
    assert "attachment" in downloaded_report.headers["Content-Disposition"]
    assert len(report["traces"]) == 2
>>>>>>> 3b72730 (Add event log service components and update project structure)
