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


@pytest.fixture
def conformance_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    log_root = tmp_path / "logs"
    model_root = tmp_path / "models"
    model_root.mkdir()
    (model_root / "test.bpmn").write_text(BPMN_MODEL, encoding="utf-8")
    monkeypatch.setenv("EVENT_LOG_ROOT", str(log_root))
    monkeypatch.setenv("EVENT_LOG_CONTAINER_VERSION", "test-version")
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


def _seal_trace(client, app_module, case_id: str) -> None:
    model_path = app_module.BPMN_MODEL_ROOT / "test.bpmn"
    response = client.post(
        f"/traces/bpmn/{case_id}/seal",
        json={
            "process_instance_key": f"process-{case_id}",
            "process_definition_id": "Process_test",
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
            "process_state": "COMPLETED",
            "completed_at": "2026-11-29T10:01:00+00:00",
        },
    )
    assert response.status_code == 200


def test_bpmn_conformance_ui_lists_scopes_and_cases(conformance_client):
    client, app_module = conformance_client
    _post_activity(client, "case-1", "Review request")

    page = client.get("/conformance")
    cases = client.get(
        "/conformance/cases",
        query_string={"log_file": app_module.xes_file_path("bpmn").name},
    )

    assert page.status_code == 200
    assert b"Test process" in page.data
    assert b"activity_mapping" not in page.data
    assert b"event-name mapping" not in page.data
    assert cases.status_code == 200
    assert cases.json["cases"][0]["case_id"] == "case-1"
    assert cases.json["cases"][0]["events"] == ["Review request"]
    assert cases.json["cases"][0]["state"] == "active"


def test_bpmn_conformance_requires_a_completed_sealed_trace(conformance_client):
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
    assert b"not a completed, sealed BPMN trace yet" in response.data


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
    unmapped_trace = next(
        trace for trace in report["traces"] if trace["case_id"] == "case-bad"
    )
    assert unmapped_trace["unmapped_activities"] == ["Unmapped activity"]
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
