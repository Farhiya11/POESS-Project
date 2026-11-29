import asyncio
import importlib.util
import json
import logging
import json as json_module
import sys
from pathlib import Path

import pytest

from integration.preparedness.episode_store import PreparednessEpisodeStore

INTEGRATION_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(INTEGRATION_DIR))
APP_SPEC = importlib.util.spec_from_file_location(
    "preparedness_communication_app", INTEGRATION_DIR / "app.py"
)
assert APP_SPEC is not None and APP_SPEC.loader is not None
communication_app = importlib.util.module_from_spec(APP_SPEC)
sys.modules[APP_SPEC.name] = communication_app
APP_SPEC.loader.exec_module(communication_app)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    store = PreparednessEpisodeStore(tmp_path / "episodes.json")
    monkeypatch.setattr(communication_app, "preparedness_episode_store", store)
    emitted_events = []

    class CallbackResponse:
        def raise_for_status(self):
            return None

    def capture_callback(url, *, json, timeout):
        event = dict(json)
        event["url"] = url
        event["timeout"] = timeout
        event["payload"] = json_module.loads(event["payload"])
        emitted_events.append(event)
        return CallbackResponse()

    monkeypatch.setattr(communication_app.requests, "post", capture_callback)
    monkeypatch.setattr(
        communication_app, "preparedness_model_sha256", lambda: "a" * 64
    )
    monkeypatch.setattr(
        communication_app, "_schedule_completion_watcher", lambda completion: None
    )
    workflow = communication_app.preparedness_workflow
    monkeypatch.setattr(
        workflow.process_service,
        "publish_alert_level",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        workflow.process_service,
        "publish_refresh_decision",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        workflow.process_service,
        "cancel_refresh_process",
        lambda *args, **kwargs: None,
    )
    communication_app.app.config["TEST_PREPAREDNESS_EVENTS"] = emitted_events
    return communication_app.app.test_client()


def send_decision(client, payload: dict, *, event_wrapper: bool = False):
    refresh_id = payload.get("refresh_id")
    workflow = communication_app.preparedness_workflow
    if (
        isinstance(refresh_id, str)
        and refresh_id.strip()
        and workflow.episode_store.refresh_process_for(refresh_id) is None
    ):
        register_refresh_process(
            refresh_id,
            f"process-{refresh_id}",
        )
    event = {"decision_json": json.dumps(payload)}
    body = {"event": event} if event_wrapper else event
    return client.post(
        "/preparedness_decision",
        json=body,
    )


def register_refresh_process(refresh_id: str, process_instance_key: str) -> str:
    workflow = communication_app.preparedness_workflow
    case_id = workflow.refresh_case_id(refresh_id)
    workflow.episode_store.record_refresh_process(
        refresh_id,
        process_instance_key,
        case_id,
        "copenhagen",
    )
    return case_id


def test_siddhi_disabled_policy_does_not_change_episode_state(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        communication_app.preparedness_workflow,
        "publish_refresh_outcome",
        lambda *args, **kwargs: None,
    )
    response = send_decision(
        client,
        {
            "status": "disabled",
            "refresh_id": "refresh-1",
            "location_id": "copenhagen",
            "forecasts_json": "[]",
            "policy_json": "",
        },
        event_wrapper=True,
    )

    assert response.status_code == 200
    assert response.json["status"] == "disabled"
    logged = client.application.config["TEST_PREPAREDNESS_EVENTS"]
    assert logged[0]["event"] == "PreparednessRefreshDisabled"
    assert logged[0]["case_id"] == "preparedness-refresh-refresh-1"
    assert logged[0]["process_engine"] == "BPMN"
    assert logged[0]["payload"]["decision"]["forecasts_json"] == "[]"
    assert logged[0]["url"] == communication_app.SIDDHI_CALLBACK_URL
    evaluation = next(
        event
        for event in logged
        if event["event"] == "Process and evaluate DMI forecast"
    )
    assert evaluation["payload"]["lifecycle"] == "skipped"
    assert evaluation["payload"]["status"] == "disabled"
    assert evaluation["url"] == communication_app.EVENT_LOGGER_URL
    assert not any(
        event["event"] == "Determine location-specific DMI warning category"
        for event in logged
    )
    assert not communication_app.preparedness_workflow.episode_store.has_processed_refresh(
        "copenhagen", "refresh-1"
    )


def test_siddhi_none_decision_clears_and_deduplicates_refresh(
    client, caplog
) -> None:
    caplog.set_level(logging.INFO)
    payload = {
        "status": "decision",
        "refresh_id": "refresh-1",
        "location_id": "copenhagen",
        "alert_level": "NONE",
        "dmi_warning_category": "NONE",
        "time_to_critical_hours": None,
        "forecast_value_cm": None,
        "critical_level_cm": 100.0,
        "category_time_to_critical_hours": None,
        "category_forecast_value_cm": None,
        "reason": "no_threshold_exceedance_within_forecast_horizon",
    }

    response = send_decision(client, payload)
    duplicate = send_decision(client, payload)

    assert response.status_code == 200
    assert response.json["status"] == "clear"
    assert "DMI forecast outcome refresh=refresh-1" in caplog.text
    assert duplicate.status_code == 200
    assert duplicate.json["status"] == "duplicate"
    assert communication_app.preparedness_workflow.episode_store.has_processed_refresh(
        "copenhagen", "refresh-1"
    )


def test_invalid_siddhi_decision_is_rejected(client) -> None:
    response = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "refresh-1",
            "location_id": "copenhagen",
            "alert_level": "UNRECOGNIZED",
            "dmi_warning_category": "NONE",
            "reason": "invalid",
        },
    )

    assert response.status_code == 400
    assert response.json["error"] == "alert_level is invalid"


def test_invalid_dmi_warning_category_is_rejected(client) -> None:
    response = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "refresh-1",
            "location_id": "copenhagen",
            "alert_level": "NONE",
            "dmi_warning_category": "CATEGORY_4",
            "reason": "invalid",
        },
    )

    assert response.status_code == 400
    assert response.json["error"] == "dmi_warning_category is invalid"


def test_category_change_is_sent_to_the_existing_camunda_process(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    register_refresh_process("refresh-1", "process-1")
    register_refresh_process("refresh-2", "process-2")
    published_updates = []
    monkeypatch.setattr(
        workflow.process_service,
        "publish_alert_level",
        lambda case_id, refresh_id, decision: published_updates.append(
            (case_id, refresh_id, decision)
        ),
    )

    def active_payload(refresh_id: str, category: str) -> dict:
        return {
            "status": "decision",
            "refresh_id": refresh_id,
            "location_id": "copenhagen",
            "alert_level": "INFORMATION",
            "dmi_warning_category": category,
            "time_to_critical_hours": 5.0,
            "forecast_value_cm": 145.0,
            "critical_level_cm": 125.0,
            "category_time_to_critical_hours": 5.0,
            "category_forecast_value_cm": 145.0,
            "reason": "threshold_exceeded_within_information_window",
        }

    opened = send_decision(client, active_payload("refresh-1", "CATEGORY_1"))
    changed = send_decision(client, active_payload("refresh-2", "CATEGORY_2"))

    assert opened.status_code == 200
    assert changed.status_code == 200
    assert changed.json["alert_level"] == "INFORMATION"
    assert changed.json["dmi_warning_category"] == "CATEGORY_2"
    assert len(published_updates) == 1
    case_id, refresh_id, updated_decision = published_updates[0]
    assert case_id == "preparedness-refresh-refresh-1"
    assert refresh_id == "refresh-2"
    assert updated_decision.dmi_warning_category == "CATEGORY_2"
    variables = workflow.process_service.decision_variables(
        case_id, refresh_id, updated_decision
    )
    assert variables["alertLevel"] == "INFORMATION"
    assert variables["dmiWarningCategory"] == "CATEGORY_2"
    assert variables["categoryForecastValueCm"] == 145.0
    episode_case_id = workflow.episode_store.case_id_for("copenhagen")
    assert episode_case_id == case_id
    assert (
        workflow.episode_store.dmi_warning_category_for(episode_case_id)
        == "CATEGORY_2"
    )


def test_preparedness_audit_events_keep_snapshots_and_episode_case_id(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    register_refresh_process("refresh-active", "process-1")
    monkeypatch.setattr(
        workflow.process_service,
        "publish_alert_level",
        lambda *args, **kwargs: None,
    )
    payload = {
        "status": "decision",
        "refresh_id": "refresh-active",
        "location_id": "copenhagen",
        "alert_level": "INFORMATION",
        "dmi_warning_category": "CATEGORY_1",
        "time_to_critical_hours": 5.0,
        "forecast_value_cm": 145.0,
        "critical_level_cm": 125.0,
        "category_time_to_critical_hours": 5.0,
        "category_forecast_value_cm": 145.0,
        "reason": "threshold_exceeded_within_information_window",
        "forecasts_json": '[{"sea_level_cm":145.0,"lead_time_hours":5}]',
        "policy_json": '{"forecast_horizon_hours":36}',
    }

    response = send_decision(client, payload)
    clear_response = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "refresh-clear",
            "location_id": "copenhagen",
            "alert_level": "NONE",
            "dmi_warning_category": "NONE",
            "time_to_critical_hours": None,
            "forecast_value_cm": None,
            "critical_level_cm": 125.0,
            "category_time_to_critical_hours": None,
            "category_forecast_value_cm": None,
            "reason": "no_threshold_exceedance_within_forecast_horizon",
            "forecasts_json": "[]",
            "policy_json": "{}",
        },
    )

    assert response.status_code == 200
    assert clear_response.json["transition"] == "cleared"
    events = client.application.config["TEST_PREPAREDNESS_EVENTS"]
    evaluated = next(
        event for event in events
        if event["event"] == "PreparednessRefreshEvaluated"
    )
    opened = next(
        event for event in events
        if event["event"] == "PreparednessEpisodeOpened"
    )
    assert evaluated["case_id"] == response.json["case_id"]
    assert evaluated["payload"]["decision"]["forecasts_json"] == payload[
        "forecasts_json"
    ]
    assert evaluated["payload"]["decision"]["policy_json"] == payload[
        "policy_json"
    ]
    assert opened["payload"]["process_instance_key"] == "process-1"
    cleared = next(
        event for event in events
        if event["event"] == "PreparednessEpisodeCleared"
    )
    assert cleared["case_id"] == response.json["case_id"]
    assert cleared["payload"]["previous_alert_level"] == "INFORMATION"
    actions = [
        event
        for event in events
        if event["event"]
        in {
            "Process and evaluate DMI forecast",
            "Determine location-specific DMI warning category",
        }
    ]
    assert [event["event"] for event in actions[:2]] == [
        "Process and evaluate DMI forecast",
        "Determine location-specific DMI warning category",
    ]
    assert all(event["role"] == "KDI" for event in actions)
    assert all(event["url"] == communication_app.EVENT_LOGGER_URL for event in actions)
    assert all(event["payload"]["origin"] == "dmi" for event in actions)
    assert all(event["payload"]["process_mode"] == "parent" for event in actions)
    category_event = next(
        event
        for event in actions
        if event["event"] == "Determine location-specific DMI warning category"
    )
    assert category_event["payload"]["dmi_warning_category"] == "CATEGORY_1"
    assert category_event["payload"]["lifecycle"] == "complete"


def test_clear_and_duplicate_refreshes_are_logged(client) -> None:
    payload = {
        "status": "decision",
        "refresh_id": "refresh-none",
        "location_id": "copenhagen",
        "alert_level": "NONE",
        "dmi_warning_category": "NONE",
        "time_to_critical_hours": None,
        "forecast_value_cm": None,
        "critical_level_cm": 100.0,
        "category_time_to_critical_hours": None,
        "category_forecast_value_cm": None,
        "reason": "no_threshold_exceedance_within_forecast_horizon",
        "forecasts_json": "[]",
        "policy_json": "{}",
    }

    first = send_decision(client, payload)
    duplicate = send_decision(client, payload)

    assert first.status_code == 200
    assert duplicate.json["status"] == "duplicate"
    events = client.application.config["TEST_PREPAREDNESS_EVENTS"]
    assert [event["event"] for event in events[:4]] == [
        "Process and evaluate DMI forecast",
        "Determine location-specific DMI warning category",
        "PreparednessRefreshEvaluated",
        "PreparednessRefreshDuplicate",
    ]
    assert events[0]["case_id"] == "preparedness-refresh-refresh-none"
    assert events[1]["case_id"] == "preparedness-refresh-refresh-none"
    assert sum(
        event["event"] == "Determine location-specific DMI warning category"
        for event in events
    ) == 1


def test_forecast_refresh_logs_evaluation_start(client, monkeypatch) -> None:
    workflow = communication_app.preparedness_workflow
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: "process-1",
    )
    monkeypatch.setattr(
        workflow,
        "submit_forecast_to_siddhi",
        lambda payload: None,
    )

    result = workflow.start_forecast_refresh(
        "refresh-start",
        "copenhagen",
        "[]",
        "{}",
    )

    assert result["submission_status"] == "submitted"
    evaluation = next(
        event
        for event in client.application.config["TEST_PREPAREDNESS_EVENTS"]
        if event["event"] == "Process and evaluate DMI forecast"
    )
    assert evaluation["payload"]["lifecycle"] == "started"
    assert evaluation["payload"]["origin"] == "dmi"
    assert evaluation["payload"]["process_mode"] == "parent"
    assert evaluation["role"] == "KDI"
    assert evaluation["case_id"] == "preparedness-refresh-refresh-start"
    assert evaluation["url"] == communication_app.EVENT_LOGGER_URL
    assert evaluation["payload"]["trace_class"] == "activity"
    refresh_received = next(
        event
        for event in client.application.config["TEST_PREPAREDNESS_EVENTS"]
        if event["event"] == "DMI forecast refresh received"
    )
    assert refresh_received["payload"]["trace_class"] == "audit"


def test_simulation_refreshes_reuse_one_parent_process(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started_processes = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started_processes.append(variables) or "parent-process",
    )
    monkeypatch.setattr(
        workflow,
        "submit_forecast_to_siddhi",
        lambda payload: None,
    )

    information = workflow.start_forecast_refresh(
        "simulation-information",
        "simulation-location",
        "[]",
        "{}",
        simulation_id="simulation-1",
    )
    workflow.episode_store.update_episode(
        "simulation-location",
        True,
        new_case_id=information["case_id"],
    )
    state = workflow.start_forecast_refresh(
        "simulation-state",
        "simulation-location",
        "[]",
        "{}",
        simulation_id="simulation-1",
    )

    assert len(started_processes) == 1
    assert state["process_instance_key"] == information["process_instance_key"]
    assert state["case_id"] == information["case_id"]
    assert state["process_mode"] == "shared"
    assert workflow.episode_store.refresh_process_for("simulation-state") == {
        "process_instance_key": "parent-process",
        "case_id": information["case_id"],
        "location_id": "simulation-location",
        "process_mode": "shared",
        "simulation_id": "simulation-1",
    }
    evaluation_events = [
        event
        for event in client.application.config["TEST_PREPAREDNESS_EVENTS"]
        if event["event"] == "Process and evaluate DMI forecast"
        and event["payload"].get("lifecycle") == "started"
    ]
    assert [
        (
            event["payload"]["origin"],
            event["payload"]["process_mode"],
        )
        for event in evaluation_events
    ] == [("simulation", "parent"), ("simulation", "shared")]

    restored_store = PreparednessEpisodeStore(workflow.episode_store.path)
    assert restored_store.simulation_process_for("simulation-1") == {
        "process_instance_key": "parent-process",
        "case_id": information["case_id"],
        "location_id": "simulation-location",
        "process_mode": "parent",
        "simulation_id": "simulation-1",
    }


def test_simulation_refresh_does_not_start_a_second_process_without_episode(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started_processes = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started_processes.append(variables) or "parent-process",
    )
    monkeypatch.setattr(
        workflow,
        "submit_forecast_to_siddhi",
        lambda payload: None,
    )
    workflow.start_forecast_refresh(
        "simulation-information",
        "simulation-location",
        "[]",
        "{}",
        simulation_id="simulation-1",
    )

    with pytest.raises(RuntimeError, match="no active preparedness episode"):
        workflow.start_forecast_refresh(
            "simulation-state",
            "simulation-location",
            "[]",
            "{}",
            simulation_id="simulation-1",
        )

    assert len(started_processes) == 1


def test_forecast_route_forwards_optional_simulation_id(client) -> None:
    route = communication_app.preparedness_workflow.forecast_route
    received = {}
    route._start_refresh = lambda *args, **kwargs: (
        received.update(arguments=args, keywords=kwargs)
        or {"submission_status": "submitted"}
    )

    response = client.post(
        "/preparedness/forecast_refreshes",
        json={
            "refresh_id": "simulation-information",
            "location_id": "simulation-location",
            "simulation_id": "simulation-1",
            "forecasts_json": "[]",
            "policy_json": "{}",
        },
    )

    assert response.status_code == 202
    assert received["keywords"] == {"simulation_id": "simulation-1"}


def test_refresh_decision_sends_category_and_level_in_one_message(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    refresh_id = "refresh-single-result"
    workflow.episode_store.record_refresh_process(
        refresh_id,
        "process-1",
        "case-1",
        "copenhagen",
    )
    workflow.episode_store.record_refresh_outcome(
        refresh_id,
        {
            "decision_status": "pending",
            "message_published": False,
            "submission_status": "submitted",
        },
    )
    published_messages = []
    monkeypatch.setattr(
        workflow.process_service,
        "publish_refresh_decision",
        lambda message_refresh_id, variables: published_messages.append(
            (message_refresh_id, variables)
        ),
    )

    workflow.publish_refresh_outcome(
        refresh_id,
        "decision",
        {
            "body": {
                "status": "decision",
                "transition": "opened",
                "alert_level": "INFORMATION",
                "dmi_warning_category": "CATEGORY_2",
                "location_id": "copenhagen",
                "reason": "threshold_exceeded",
                "forecast_value_cm": 145.0,
                "time_to_critical_hours": 5.0,
            }
        },
    )

    assert len(published_messages) == 1
    message_refresh_id, variables = published_messages[0]
    assert message_refresh_id == refresh_id
    assert variables["refreshId"] == refresh_id
    assert variables["alertLevel"] == "INFORMATION"
    assert variables["dmiWarningCategory"] == "CATEGORY_2"


def test_shared_simulation_outcome_does_not_publish_refresh_decision(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    refresh_id = "simulation-state"
    workflow.episode_store.record_refresh_process(
        refresh_id,
        "parent-process",
        "simulation-case",
        "simulation-location",
        simulation_id="simulation-1",
        process_mode="shared",
    )
    published_messages = []
    monkeypatch.setattr(
        workflow.process_service,
        "publish_refresh_decision",
        lambda message_refresh_id, variables: published_messages.append(
            (message_refresh_id, variables)
        ),
    )

    workflow.publish_refresh_outcome(
        refresh_id,
        "decision",
        {
            "body": {
                "alert_level": "STATE",
                "dmi_warning_category": "CATEGORY_2",
                "location_id": "simulation-location",
                "transition": "escalated",
            },
        },
    )

    assert published_messages == []
    assert workflow.episode_store.refresh_outcome_for(refresh_id)[
        "message_published"
    ] is True


def test_preparedness_event_retries_keep_the_same_event_id(client) -> None:
    workflow = communication_app.preparedness_workflow
    event = "Process and evaluate DMI forecast"
    payload = {
        "event_type": "forecast_evaluated",
        "lifecycle": "complete",
    }

    for _ in range(2):
        workflow.emit_event(
            event,
            "case-1",
            "refresh-1",
            "copenhagen",
            payload,
            role="KDI",
            durable=True,
            required=True,
        )

    logged = client.application.config["TEST_PREPAREDNESS_EVENTS"]
    assert len(logged) == 2
    assert logged[0]["event_id"] == logged[1]["event_id"]
    assert logged[0]["payload"]["event_id"] == logged[0]["event_id"]
    assert logged[0]["payload"]["trace_class"] == "activity"


def test_durable_police_events_are_classified_out_of_scope(client) -> None:
    workflow = communication_app.preparedness_workflow
    workflow.emit_event(
        "Police notified",
        "case-1",
        "refresh-1",
        "copenhagen",
        {"event_type": "police_notified", "lifecycle": "complete"},
        role="police",
        durable=True,
        required=True,
    )

    logged = client.application.config["TEST_PREPAREDNESS_EVENTS"]
    assert len(logged) == 1
    assert logged[0]["payload"]["trace_class"] == "out_of_scope"


def test_forecast_submission_failure_logs_evaluation_failure(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    ordering = []
    emit_event = workflow.emit_event

    def capture_event(event, case_id, refresh_id, location_id, payload, **kwargs):
        if event == "Process and evaluate DMI forecast":
            ordering.append(payload["lifecycle"])
        return emit_event(
            event,
            case_id,
            refresh_id,
            location_id,
            payload,
            **kwargs,
        )

    monkeypatch.setattr(workflow, "emit_event", capture_event)
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: "process-1",
    )
    monkeypatch.setattr(
        workflow.process_service,
        "cancel_refresh_process",
        lambda process_instance_key: ordering.append("cancel"),
    )
    monkeypatch.setattr(
        workflow,
        "_schedule_completion",
        lambda completion: ordering.append("schedule"),
    )

    def fail_submission(payload):
        raise communication_app.requests.ConnectionError("Siddhi unavailable")

    monkeypatch.setattr(workflow, "submit_forecast_to_siddhi", fail_submission)

    result = workflow.start_forecast_refresh(
        "refresh-failed",
        "copenhagen",
        "[]",
        "{}",
    )

    assert result["submission_status"] == "failed"
    events = [
        event
        for event in client.application.config["TEST_PREPAREDNESS_EVENTS"]
        if event["event"] == "Process and evaluate DMI forecast"
    ]
    assert [event["payload"]["lifecycle"] for event in events] == [
        "started",
        "failed",
    ]
    assert events[1]["error"] == "forecast_submission_failed"
    assert ordering == ["started", "failed", "cancel", "schedule"]


def test_required_start_event_failure_cancels_without_sealing(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: "process-1",
    )
    cancelled = []
    scheduled = []
    monkeypatch.setattr(
        workflow.process_service,
        "cancel_refresh_process",
        lambda process_instance_key: cancelled.append(process_instance_key),
    )
    monkeypatch.setattr(
        workflow,
        "_schedule_completion",
        lambda completion: scheduled.append(completion),
    )

    def fail_start_event(event, case_id, refresh_id, location_id, payload, **kwargs):
        if (
            event == "Process and evaluate DMI forecast"
            and payload.get("lifecycle") == "started"
        ):
            raise RuntimeError("required start event was not persisted")

    monkeypatch.setattr(workflow, "emit_event", fail_start_event)

    with pytest.raises(RuntimeError, match="required start event"):
        workflow.start_forecast_refresh(
            "refresh-start-log-failed",
            "copenhagen",
            "[]",
            "{}",
        )

    outcome = workflow.episode_store.refresh_outcome_for(
        "refresh-start-log-failed"
    )
    assert cancelled == ["process-1"]
    assert scheduled == []
    assert outcome["submission_status"] == "failed"
    assert outcome["trace_completion_blocked"] is True
    assert outcome["process_cancelled"] is True


def test_required_failure_event_failure_cancels_without_sealing(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: "process-1",
    )
    cancelled = []
    scheduled = []
    monkeypatch.setattr(
        workflow.process_service,
        "cancel_refresh_process",
        lambda process_instance_key: cancelled.append(process_instance_key),
    )
    monkeypatch.setattr(
        workflow,
        "_schedule_completion",
        lambda completion: scheduled.append(completion),
    )

    def fail_submission(payload):
        raise communication_app.requests.ConnectionError("Siddhi unavailable")

    def fail_failed_event(event, case_id, refresh_id, location_id, payload, **kwargs):
        if (
            event == "Process and evaluate DMI forecast"
            and payload.get("lifecycle") == "failed"
        ):
            raise RuntimeError("required failed event was not persisted")

    monkeypatch.setattr(workflow, "emit_event", fail_failed_event)
    monkeypatch.setattr(workflow, "submit_forecast_to_siddhi", fail_submission)

    with pytest.raises(RuntimeError, match="required failed event"):
        workflow.start_forecast_refresh(
            "refresh-failure-log-failed",
            "copenhagen",
            "[]",
            "{}",
        )

    outcome = workflow.episode_store.refresh_outcome_for(
        "refresh-failure-log-failed"
    )
    assert cancelled == ["process-1"]
    assert scheduled == []
    assert outcome["trace_completion_blocked"] is True
    assert outcome["process_cancelled"] is True


def test_log_callback_failure_does_not_fail_preparedness_response(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    import requests

    class EventLoggerResponse:
        def raise_for_status(self):
            return None

    def fail_callback_only(url, **kwargs):
        if url == communication_app.SIDDHI_CALLBACK_URL:
            raise requests.ConnectionError("Siddhi is unavailable")
        return EventLoggerResponse()

    monkeypatch.setattr(
        communication_app.preparedness_workflow,
        "publish_refresh_outcome",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        communication_app.requests, "post", fail_callback_only
    )
    response = send_decision(
        client,
        {
            "status": "disabled",
            "refresh_id": "refresh-log-down",
            "location_id": "copenhagen",
            "forecasts_json": "[]",
            "policy_json": "",
        },
    )

    assert response.status_code == 200
    assert response.json["status"] == "disabled"


def test_preparedness_task_logs_bpmn_activity_and_outcome(client, capsys) -> None:
    result = asyncio.run(
        communication_app.preparedness_workflow.task_handlers.perform(
            "internalPreparedness",
            "Internal preparedness",
            "episode-1",
            "INTERNAL",
            "refresh-1",
            "copenhagen",
        )
    )

    assert result == {"internalPreparednessCompleted": True}
    assert (
        "[Camunda] Simulating internalPreparedness for case episode-1 "
        "(refresh refresh-1) at alert level INTERNAL"
        in capsys.readouterr().out
    )
    event = client.application.config["TEST_PREPAREDNESS_EVENTS"][-1]
    assert event["event"] == "Internal preparedness"
    assert event["case_id"] == "episode-1"
    assert event["role"] == "camunda"
    assert event["payload"]["lifecycle"] == "complete"
    assert event["payload"]["location_id"] == "copenhagen"
    assert event["url"] == communication_app.EVENT_LOGGER_URL


def test_preparedness_task_does_not_complete_if_event_was_not_persisted(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    import requests

    def fail_post(*args, **kwargs):
        raise requests.ConnectionError("event logger is unavailable")

    monkeypatch.setattr(communication_app.requests, "post", fail_post)
    with pytest.raises(RuntimeError, match="was not persisted"):
        asyncio.run(
            communication_app.preparedness_workflow.task_handlers.perform(
                "internalPreparedness",
                "Internal preparedness",
                "episode-1",
                "INTERNAL",
                "refresh-1",
                "copenhagen",
            )
        )


def test_completion_watcher_waits_for_terminal_state_before_sealing(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = communication_app.preparedness_workflow.episode_store
    case_id = store.update_episode("copenhagen", qualifies=True)
    assert case_id is not None
    process_key = "process-completion-test"
    store.record_process_instance(
        case_id,
        process_key,
        process_definition_id="Process_test",
        model_sha256="b" * 64,
    )
    store.begin_trace_completion(
        case_id,
        process_key,
        "copenhagen",
        "Process_test",
        "b" * 64,
        "refresh-clear",
        "2026-11-29T10:00:00+00:00",
    )
    completion = store.pending_completion_records()[0]

    class PollResponse:
        def __init__(self, status_code, body=None):
            self.status_code = status_code
            self.body = body or {}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise communication_app.requests.HTTPError(
                    f"HTTP {self.status_code}"
                )

        def json(self):
            return self.body

    poll_responses = iter(
        [
            PollResponse(404),
            PollResponse(200, {"state": "ACTIVE"}),
            PollResponse(
                200,
                {
                    "state": "COMPLETED",
                    "endDate": "2026-11-29T10:02:00Z",
                },
            ),
        ]
    )
    seal_requests = []

    class SealResponse:
        def raise_for_status(self):
            return None

    def capture_get(url, *, timeout):
        return next(poll_responses)

    def capture_seal(url, *, json, timeout):
        seal_requests.append({"url": url, "body": json})
        return SealResponse()

    monkeypatch.setattr(communication_app.requests, "get", capture_get)
    monkeypatch.setattr(communication_app.requests, "post", capture_seal)
    monkeypatch.setattr(
        communication_app, "TRACE_COMPLETION_POLL_INTERVAL_SECONDS", 0
    )

    communication_app.trace_monitor.watch(completion)

    assert len(seal_requests) == 1
    assert seal_requests[0]["body"]["process_state"] == "COMPLETED"
    assert seal_requests[0]["body"]["process_instance_key"] == process_key
    assert seal_requests[0]["body"]["completed_at"] == "2026-11-29T10:02:00+00:00"
    assert store.pending_completion_records() == []


def test_preparedness_task_failure_is_logged_then_reraised(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_print(*args, **kwargs):
        raise RuntimeError("simulated task failure")

    monkeypatch.setattr("builtins.print", fail_print)
    with pytest.raises(RuntimeError, match="simulated task failure"):
        asyncio.run(
            communication_app.preparedness_workflow.task_handlers.perform(
                "staffPreparedness",
                "Staff preparedness",
                "episode-1",
                "STATE",
                "refresh-1",
                "copenhagen",
            )
        )

    event = client.application.config["TEST_PREPAREDNESS_EVENTS"][-1]
    assert event["event"] == "Staff preparedness"
    assert event["payload"]["lifecycle"] == "failed"
    assert event["error"] == "simulated task failure"


def test_siddhi_routes_communication_callbacks_and_keeps_input_snapshots() -> None:
    siddhi_app = INTEGRATION_DIR.parent / "cep/apps/PreparednessDecisionApp.siddhi"
    source = siddhi_app.read_text(encoding="utf-8")
    dcr_app = INTEGRATION_DIR.parent / "cep/apps/DCRApp.siddhi"
    dcr_source = dcr_app.read_text(encoding="utf-8")

    assert 'receiver.url="http://0.0.0.0:7072/middleman"' in source
    assert "publisher.url='http://event_logs_service:5010/log'" in source
    assert '"DCR" as process_engine' in source
    assert '"DCR" as process_engine' in dcr_source
    assert '"BPMN"' in source
    assert "forecasts_json: forecastsJson" in source
    assert "policy_json: policyJson" in source
