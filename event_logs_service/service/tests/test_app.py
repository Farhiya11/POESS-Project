import importlib.util
import json
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


SERVICE_APP = Path(__file__).resolve().parents[1] / "app.py"
PROJECT_ROOT = SERVICE_APP.parents[2]


@pytest.fixture
def log_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    log_dir = tmp_path / "logs"
    model_dir = tmp_path / "models"
    monkeypatch.setenv("EVENT_LOG_ROOT", str(log_dir))
<<<<<<< HEAD
    monkeypatch.setenv("POESS_APPLICATION_VERSION", "test-app-version")
    monkeypatch.setenv("EVENT_LOG_CONTAINER_VERSION", "legacy-image-version")
=======
    monkeypatch.setenv("EVENT_LOG_CONTAINER_VERSION", "test-version")
>>>>>>> 3b72730 (Add event log service components and update project structure)
    monkeypatch.setenv("BPMN_MODEL_ROOT", str(model_dir))
    for path in (PROJECT_ROOT, SERVICE_APP.parent):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location("event_log_service_test_app", SERVICE_APP)
    assert spec is not None and spec.loader is not None
    service_app = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = service_app
    spec.loader.exec_module(service_app)
    return service_app.app.test_client(), service_app


def test_log_endpoint_preserves_preparedness_snapshot_in_json_and_xes(log_client):
    client, service_app = log_client
    decision = {
        "forecasts_json": '[{"sea_level_cm":145.0,"lead_time_hours":5}]',
        "policy_json": '{"forecast_horizon_hours":36}',
        "alert_level": "INFORMATION",
    }
    body = {
        "event": "Internal preparedness",
        "process_engine": "BPMN",
        "case_id": "episode-1",
        "order_id": "refresh-1",
        "timestamp": "2026-11-28T12:00:00+00:00",
        "role": "camunda",
        "payload": json.dumps(
            {
                "process_name": "Storm Surge Preparedness",
                "lifecycle": "complete",
                "decision": decision,
            }
        ),
    }

    response = client.post("/log", json=body)

    assert response.status_code == 200
    stored = json.loads(
        service_app.event_store_path("bpmn").read_text(encoding="utf-8")
    )
    assert stored[0]["payload"]["decision"] == decision
    assert stored[0]["case_id"] == "episode-1"

    root = ET.parse(service_app.xes_file_path("bpmn")).getroot()
    trace = root.find("trace")
    assert trace is not None
    assert trace.find("string[@key='concept:name']").attrib["value"] == "episode-1"
    event = trace.find("event")
    assert event is not None
    assert event.find("string[@key='process_engine']").attrib["value"] == "BPMN"
    assert event.find("string[@key='concept:name']").attrib["value"] == (
        "Internal preparedness"
    )
    decision_attribute = event.find("string[@key='payload:decision']")
    assert decision_attribute is not None
    assert json.loads(decision_attribute.attrib["value"]) == decision


def test_log_endpoint_deduplicates_retries_by_event_id(log_client):
    client, service_app = log_client
    body = {
        "event": "Process and evaluate DMI forecast",
        "event_id": "poess-refresh-1-evaluation-complete",
        "process_engine": "BPMN",
        "case_id": "refresh-1",
        "order_id": "refresh-1",
        "timestamp": "2026-11-28T12:00:00+00:00",
        "role": "KDI",
        "payload": {
            "event_type": "forecast_evaluated",
            "lifecycle": "complete",
        },
    }

    first = client.post("/log", json=body)
    retry = client.post(
        "/log",
        json={
            **body,
            "timestamp": "2026-11-28T12:00:05+00:00",
        },
    )

    assert first.status_code == 200
    assert first.json["status"] == "logged"
    assert retry.status_code == 200
    assert retry.json["status"] == "duplicate"
    stored = json.loads(
        service_app.event_store_path("bpmn").read_text(encoding="utf-8")
    )
    assert len(stored) == 1
    assert stored[0]["event_id"] == body["event_id"]
    root = ET.parse(service_app.xes_file_path("bpmn")).getroot()
    assert len(root.findall("trace/event")) == 1
    assert (
        root.find("trace/event/string[@key='poess:event_id']").attrib["value"]
        == body["event_id"]
    )


def test_log_endpoint_rejects_reuse_of_event_id_for_different_event(log_client):
    client, service_app = log_client
    body = {
        "event": "Process and evaluate DMI forecast",
        "event_id": "poess-refresh-1-evaluation-complete",
        "process_engine": "BPMN",
        "case_id": "refresh-1",
        "timestamp": "2026-11-28T12:00:00+00:00",
        "payload": {"lifecycle": "complete"},
    }

    first = client.post("/log", json=body)
    conflict = client.post(
        "/log",
        json={**body, "event": "Determine location-specific DMI warning category"},
    )

    assert first.status_code == 200
    assert conflict.status_code == 409
    assert conflict.json["status"] == "conflict"
    stored = json.loads(
        service_app.event_store_path("bpmn").read_text(encoding="utf-8")
    )
    assert len(stored) == 1


def test_concurrent_posts_are_not_lost_from_json_or_xes(log_client):
    _, service_app = log_client

    def post_event(index: int) -> int:
        with service_app.app.test_client() as client:
            response = client.post(
                "/log",
                json={
                    "event": "Internal preparedness",
                    "process_engine": "BPMN",
                    "case_id": "episode-concurrent",
                    "timestamp": f"2026-11-28T12:00:{index:02d}+00:00",
                    "role": "camunda",
                    "payload": {"sequence": index},
                },
            )
            return response.status_code

    event_count = 32
    with ThreadPoolExecutor(max_workers=8) as executor:
        statuses = list(executor.map(post_event, range(event_count)))

    stored = json.loads(
        service_app.event_store_path("bpmn").read_text(encoding="utf-8")
    )
    root = ET.parse(service_app.xes_file_path("bpmn")).getroot()
    assert statuses == [200] * event_count
    assert len(stored) == event_count
    assert len(root.findall("trace/event")) == event_count


def test_bpmn_and_dcr_events_are_written_to_separate_folders(log_client):
    client, service_app = log_client

    for engine, activity in (("BPMN", "Internal preparedness"), ("DCR", "Payment")):
        response = client.post(
            "/log",
            json={
                "process_engine": engine,
                "event": activity,
                "case_id": f"case-{engine.lower()}",
                "timestamp": "2026-11-28T12:00:00+00:00",
                "role": "test",
            },
        )
        assert response.status_code == 200
        assert response.json["process_engine"] == engine

    bpmn_events = json.loads(
        service_app.event_store_path("bpmn").read_text(encoding="utf-8")
    )
    dcr_events = json.loads(
        service_app.event_store_path("dcr").read_text(encoding="utf-8")
    )
    assert [event["event"] for event in bpmn_events] == ["Internal preparedness"]
    assert [event["event"] for event in dcr_events] == ["Payment"]
    assert service_app.event_store_path("bpmn").parent.name == "json"
    assert service_app.event_store_path("bpmn").parent.parent.name == "bpmn"
    assert service_app.xes_file_path("bpmn").parent.name == "xes"
    assert service_app.event_store_path("dcr").parent.parent.name == "dcr"
    dcr_root = ET.parse(service_app.xes_file_path("dcr")).getroot()
    dcr_event = dcr_root.find("trace/event")
    assert dcr_event is not None
    assert dcr_event.find("string[@key='process_engine']").attrib["value"] == "DCR"


<<<<<<< HEAD
def test_log_paths_are_stable_for_each_application_version(log_client):
    _, service_app = log_client

    assert service_app.event_store_path("bpmn").name == "test-app-version_events.json"
    assert service_app.trace_metadata_path("bpmn").name == "test-app-version_traces.json"
    assert (
        service_app.xes_file_path("bpmn").name
        == "test-app-version_process_log.xes"
    )

    original_path = service_app.event_store_path("bpmn")
    service_app.APPLICATION_VERSION = "next-app-version"
=======
def test_log_paths_are_stable_for_each_container_version(log_client):
    _, service_app = log_client

    assert service_app.event_store_path("bpmn").name == "test-version_events.json"
    assert service_app.trace_metadata_path("bpmn").name == "test-version_traces.json"
    assert (
        service_app.xes_file_path("bpmn").name
        == "test-version_process_log.xes"
    )

    original_path = service_app.event_store_path("bpmn")
    service_app.CONTAINER_VERSION = "next-version"
>>>>>>> 3b72730 (Add event log service components and update project structure)
    assert service_app.event_store_path("bpmn") != original_path


def test_sealed_trace_is_idempotent_and_rejects_late_events(log_client):
    client, service_app = log_client
    process_key = "process-123"
    model_sha256 = "a" * 64
<<<<<<< HEAD
    service_app.APPLICATION_VERSION = "older-version"
=======
    service_app.CONTAINER_VERSION = "older-version"
>>>>>>> 3b72730 (Add event log service components and update project structure)
    event_response = client.post(
        "/log",
        json={
            "event": "Internal preparedness",
            "process_engine": "BPMN",
            "case_id": "episode-sealed",
            "timestamp": "2026-11-28T12:00:00+00:00",
            "payload": {"process_instance_key": process_key},
        },
    )
    assert event_response.status_code == 200

<<<<<<< HEAD
    service_app.APPLICATION_VERSION = "sealing-version"
=======
    service_app.CONTAINER_VERSION = "sealing-version"
>>>>>>> 3b72730 (Add event log service components and update project structure)
    completion = {
        "process_instance_key": process_key,
        "process_definition_id": "Process_test",
        "model_sha256": model_sha256,
        "process_state": "COMPLETED",
        "completed_at": "2026-11-28T12:01:00+00:00",
    }
    seal_response = client.post(
        "/traces/bpmn/episode-sealed/seal",
        json=completion,
    )
    duplicate_response = client.post(
        "/traces/bpmn/episode-sealed/seal",
        json=completion,
    )
<<<<<<< HEAD
    service_app.APPLICATION_VERSION = "late-event-version"
=======
    service_app.CONTAINER_VERSION = "late-event-version"
>>>>>>> 3b72730 (Add event log service components and update project structure)
    late_event_response = client.post(
        "/log",
        json={
            "event": "Information preparedness",
            "process_engine": "BPMN",
            "case_id": "episode-sealed",
            "timestamp": "2026-11-28T12:02:00+00:00",
        },
    )
<<<<<<< HEAD
    service_app.APPLICATION_VERSION = "sealing-version"
=======
    service_app.CONTAINER_VERSION = "sealing-version"
>>>>>>> 3b72730 (Add event log service components and update project structure)

    assert seal_response.status_code == 200
    assert seal_response.json["status"] == "sealed"
    assert duplicate_response.status_code == 200
    assert duplicate_response.json["status"] == "already_sealed"
    assert late_event_response.status_code == 409
    status = client.get("/traces/bpmn/episode-sealed")
    assert status.status_code == 200
    assert status.json["state"] == "sealed"
    assert status.json["outcome"] == "COMPLETED"
    assert status.json["events"] == ["Internal preparedness"]

    root = ET.parse(service_app.xes_file_path("bpmn")).getroot()
    trace = root.find("trace")
    assert trace is not None
    assert trace.find("string[@key='trace:state']").attrib["value"] == "sealed"
    assert trace.find("string[@key='trace:outcome']").attrib["value"] == "COMPLETED"
    stored = json.loads(
        service_app.event_store_path("bpmn").read_text(encoding="utf-8")
    )
    assert len(stored) == 1
