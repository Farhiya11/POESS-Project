import asyncio
import importlib.util
import json
import logging
import json as json_module
import sys
from pathlib import Path

import pytest

from integration.preparedness.episode_store import PreparednessEpisodeStore
from integration.preparedness.state import AlertLevel, PreparednessWarningDecision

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
        workflow, "_read_process_status", lambda process: ("ACTIVE", None, "")
    )
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: "process-1",
    )
    monkeypatch.setattr(
        workflow.process_service,
        "publish_alert_level",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        workflow.process_service,
        "publish_preparedness_decision",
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
    event = {"decision_json": json.dumps(payload)}
    body = {"event": event} if event_wrapper else event
    return client.post(
        "/preparedness_decision",
        json=body,
    )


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


def test_preparedness_trace_events_keep_snapshots_and_episode_case_id(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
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
    assert [event["payload"]["process_mode"] for event in actions] == [
        "parent",
        "parent",
        "shared",
        "shared",
    ]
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


def test_opened_decision_starts_process_with_decision_variables(
    client, monkeypatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started = []
    published_decisions = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started.append(variables) or "process-1",
    )
    monkeypatch.setattr(
        workflow.process_service,
        "publish_preparedness_decision",
        lambda case_id, refresh_id, decision, transition: published_decisions.append(
            (case_id, refresh_id, decision, transition)
        ),
    )
    response = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "refresh-opened",
            "location_id": "copenhagen",
            "alert_level": "INFORMATION",
            "dmi_warning_category": "CATEGORY_2",
            "time_to_critical_hours": 5.0,
            "forecast_value_cm": 145.0,
            "critical_level_cm": 125.0,
            "category_time_to_critical_hours": 5.0,
            "category_forecast_value_cm": 145.0,
            "reason": "threshold_exceeded_within_information_window",
            "origin": "simulation",
        },
    )

    assert response.status_code == 200
    assert response.json["transition"] == "opened"
    assert response.json["process_instance_key"] == "process-1"
    assert len(started) == 1
    assert started[0]["alertLevel"] == "INFORMATION"
    assert started[0]["caseId"] == response.json["case_id"]
    assert started[0]["refreshId"] == "refresh-opened"
    assert started[0]["transition"] == "opened"
    assert len(published_decisions) == 1
    assert published_decisions[0][:2] == (
        response.json["case_id"],
        "refresh-opened",
    )
    assert published_decisions[0][2].alert_level.value == "INFORMATION"
    assert published_decisions[0][3] == "opened"
    status = workflow.refresh_status("refresh-opened")
    assert status is not None
    assert status["process_instance_key"] == "process-1"
    assert status["decision_status"] == "decision"


def test_opening_decision_message_is_retried_without_restarting_process(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started = []
    published_refresh_ids = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started.append(variables) or "process-1",
    )

    def publish_decision(case_id, refresh_id, decision, transition):
        published_refresh_ids.append(refresh_id)
        if len(published_refresh_ids) == 1:
            raise RuntimeError("message broker unavailable")

    monkeypatch.setattr(
        workflow.process_service,
        "publish_preparedness_decision",
        publish_decision,
    )
    payload = {
        "status": "decision",
        "refresh_id": "refresh-retry",
        "location_id": "copenhagen",
        "alert_level": "INFORMATION",
        "dmi_warning_category": "CATEGORY_2",
        "time_to_critical_hours": 5.0,
        "forecast_value_cm": 145.0,
        "critical_level_cm": 125.0,
        "category_time_to_critical_hours": 5.0,
        "category_forecast_value_cm": 145.0,
        "reason": "threshold_exceeded_within_information_window",
    }

    first = send_decision(client, payload)
    retry = send_decision(client, payload)

    assert first.status_code == 503
    assert retry.status_code == 200
    assert retry.json["transition"] == "opened"
    assert retry.json["process_mode"] == "parent"
    assert len(started) == 1
    assert published_refresh_ids == ["refresh-retry", "refresh-retry"]


def test_dmi_and_simulation_decisions_share_active_episode_process(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started_processes = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started_processes.append(variables) or "parent-process",
    )

    information = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "dmi-open",
            "location_id": "copenhagen",
            "alert_level": "INFORMATION",
            "dmi_warning_category": "CATEGORY_1",
            "time_to_critical_hours": 5.0,
            "forecast_value_cm": 130.0,
            "critical_level_cm": 125.0,
            "category_time_to_critical_hours": 5.0,
            "category_forecast_value_cm": 130.0,
            "reason": "threshold_exceeded",
            "origin": "dmi",
        },
    )
    state = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "simulation-state",
            "location_id": "copenhagen",
            "alert_level": "STATE",
            "dmi_warning_category": "CATEGORY_2",
            "time_to_critical_hours": 3.0,
            "forecast_value_cm": 145.0,
            "critical_level_cm": 125.0,
            "category_time_to_critical_hours": 3.0,
            "category_forecast_value_cm": 145.0,
            "reason": "threshold_exceeded",
            "origin": "simulation",
        },
    )

    assert information.status_code == 200
    assert state.status_code == 200
    assert len(started_processes) == 1
    assert state.json["process_instance_key"] == "parent-process"
    assert state.json["case_id"] == information.json["case_id"]
    assert state.json["process_mode"] == "shared"
    assert workflow.episode_store.refresh_process_for("simulation-state") == {
        "process_instance_key": "parent-process",
        "case_id": information.json["case_id"],
        "location_id": "copenhagen",
        "process_mode": "shared",
    }
    assert state.json["transition"] == "escalated"


def test_clear_decision_without_active_episode_starts_standalone_process(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started_processes = []
    published_decisions = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started_processes.append(variables) or "standalone-process",
    )
    monkeypatch.setattr(
        workflow.process_service,
        "publish_preparedness_decision",
        lambda case_id, refresh_id, decision, transition: published_decisions.append(
            (case_id, refresh_id, decision, transition)
        ),
    )
    response = send_decision(
        client,
        {
            "status": "decision",
            "refresh_id": "no-warning",
            "location_id": "copenhagen",
            "alert_level": "NONE",
            "dmi_warning_category": "NONE",
            "time_to_critical_hours": None,
            "forecast_value_cm": None,
            "critical_level_cm": 125.0,
            "category_time_to_critical_hours": None,
            "category_forecast_value_cm": None,
            "reason": "no_threshold_exceedance",
        },
    )
    assert response.status_code == 200
    assert response.json["transition"] == "none"
    assert response.json["process_mode"] == "standalone"
    assert response.json["case_id"] == "preparedness-refresh-no-warning"
    assert response.json["process_instance_key"] == "standalone-process"
    assert len(started_processes) == 1
    assert started_processes[0]["alertLevel"] == "NONE"
    assert started_processes[0]["transition"] == "none"
    assert started_processes[0]["refreshId"] == "no-warning"
    assert len(published_decisions) == 1
    assert published_decisions[0][0] == response.json["case_id"]
    assert published_decisions[0][1] == "no-warning"
    assert published_decisions[0][2].alert_level is AlertLevel.NONE
    assert published_decisions[0][3] == "none"
    assert workflow.episode_store.refresh_process_for("no-warning") == {
        "process_instance_key": "standalone-process",
        "case_id": "preparedness-refresh-no-warning",
        "location_id": "copenhagen",
        "process_mode": "standalone",
    }
    reloaded_store = PreparednessEpisodeStore(workflow.episode_store.path)
    assert reloaded_store.refresh_process_for("no-warning") == {
        "process_instance_key": "standalone-process",
        "case_id": "preparedness-refresh-no-warning",
        "location_id": "copenhagen",
        "process_mode": "standalone",
    }
    status = workflow.refresh_status("no-warning")
    assert status is not None
    assert status["process_instance_key"] == "standalone-process"
    assert status["process_mode"] == "standalone"
    actions = [
        event
        for event in client.application.config["TEST_PREPAREDNESS_EVENTS"]
        if event["event"] == "Process and evaluate DMI forecast"
    ]
    assert actions[0]["payload"]["trace_class"] == "activity"


def test_standalone_no_warning_retry_reuses_process(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = communication_app.preparedness_workflow
    started_processes = []
    published_transitions = []
    monkeypatch.setattr(
        workflow.process_service,
        "start_forecast_process",
        lambda variables: started_processes.append(variables)
        or "standalone-process",
    )

    def publish_decision(case_id, refresh_id, decision, transition):
        published_transitions.append(transition)
        if len(published_transitions) == 1:
            raise RuntimeError("message broker unavailable")

    monkeypatch.setattr(
        workflow.process_service,
        "publish_preparedness_decision",
        publish_decision,
    )
    payload = {
        "status": "decision",
        "refresh_id": "no-warning-retry",
        "location_id": "copenhagen",
        "alert_level": "NONE",
        "dmi_warning_category": "NONE",
        "time_to_critical_hours": None,
        "forecast_value_cm": None,
        "critical_level_cm": 125.0,
        "category_time_to_critical_hours": None,
        "category_forecast_value_cm": None,
        "reason": "no_threshold_exceedance",
    }

    first = send_decision(client, payload)
    retry = send_decision(client, payload)

    assert first.status_code == 503
    assert retry.status_code == 200
    assert retry.json["process_instance_key"] == "standalone-process"
    assert retry.json["process_mode"] == "standalone"
    assert len(started_processes) == 1
    assert started_processes[0]["transition"] == "none"
    assert published_transitions == ["none", "none"]


def test_forecast_refreshes_are_not_accepted_by_integration(client) -> None:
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

    assert response.status_code == 404


def test_refresh_decision_status_is_persisted_for_polling(client) -> None:
    workflow = communication_app.preparedness_workflow
    refresh_id = "refresh-single-result"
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

    status = workflow.refresh_status(refresh_id)
    assert status is not None
    assert status["decision_status"] == "decision"
    assert status["variables"]["refreshId"] == refresh_id
    assert status["variables"]["alertLevel"] == "INFORMATION"
    assert status["variables"]["dmiWarningCategory"] == "CATEGORY_2"


def test_shared_refresh_status_keeps_episode_identity(client) -> None:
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

    status = workflow.refresh_status(refresh_id)
    assert status is not None
    assert status["case_id"] == "simulation-case"
    assert status["process_instance_key"] == "parent-process"
    assert status["process_mode"] == "shared"


def test_parent_forecast_activities_retry_with_the_same_event_id(client) -> None:
    workflow = communication_app.preparedness_workflow
    event = "Process and evaluate DMI forecast"
    payload = {
        "event_type": "forecast_evaluated",
        "lifecycle": "complete",
        "process_mode": "parent",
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


def test_opening_decision_message_uses_refresh_correlation_and_ttl(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    process_service = communication_app.preparedness_workflow.process_service
    published = []

    async def capture_message(name, correlation_key, variables, **options):
        published.append((name, correlation_key, variables, options))

    monkeypatch.setattr(process_service, "_publish_message", capture_message)
    monkeypatch.setattr(
        process_service, "_run_async", lambda coroutine: asyncio.run(coroutine)
    )
    decision = PreparednessWarningDecision(
        location_id="copenhagen",
        alert_level=AlertLevel.INFORMATION,
        time_to_critical_hours=5.0,
        forecast_value_cm=145.0,
        critical_level_cm=125.0,
        dmi_warning_category="CATEGORY_2",
        category_time_to_critical_hours=5.0,
        category_forecast_value_cm=145.0,
        reason="threshold_exceeded",
    )

    process_service.publish_preparedness_decision(
        "case-1", "refresh-1", decision
    )

    assert len(published) == 1
    name, correlation_key, variables, options = published[0]
    assert name == "PreparednessDecisionReceived"
    assert correlation_key == "refresh-1"
    assert variables["refreshId"] == "refresh-1"
    assert variables["caseId"] == "case-1"
    assert variables["transition"] == "opened"
    assert options == {
        "time_to_live_in_milliseconds": 60_000,
        "message_id": "preparedness-decision-refresh-1",
    }


def test_standalone_decision_message_uses_no_warning_transition(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    process_service = communication_app.preparedness_workflow.process_service
    published = []

    async def capture_message(name, correlation_key, variables, **options):
        published.append((name, correlation_key, variables))

    monkeypatch.setattr(process_service, "_publish_message", capture_message)
    monkeypatch.setattr(
        process_service, "_run_async", lambda coroutine: asyncio.run(coroutine)
    )
    decision = PreparednessWarningDecision(
        location_id="copenhagen",
        alert_level=AlertLevel.NONE,
        time_to_critical_hours=None,
        forecast_value_cm=None,
        critical_level_cm=125.0,
        dmi_warning_category="NONE",
        category_time_to_critical_hours=None,
        category_forecast_value_cm=None,
        reason="no_threshold_exceedance",
    )

    process_service.publish_preparedness_decision(
        "standalone-case", "refresh-none", decision, "none"
    )

    assert len(published) == 1
    name, correlation_key, variables = published[0]
    assert name == "PreparednessDecisionReceived"
    assert correlation_key == "refresh-none"
    assert variables["refreshId"] == "refresh-none"
    assert variables["caseId"] == "standalone-case"
    assert variables["alertLevel"] == "NONE"
    assert variables["transition"] == "none"


def test_shared_forecast_evidence_remains_audit(client) -> None:
    workflow = communication_app.preparedness_workflow
    workflow.emit_event(
        "Process and evaluate DMI forecast",
        "case-1",
        "refresh-2",
        "copenhagen",
        {
            "event_type": "forecast_evaluated",
            "lifecycle": "complete",
            "process_mode": "shared",
        },
        role="KDI",
        durable=True,
        required=True,
    )

    logged = client.application.config["TEST_PREPAREDNESS_EVENTS"]
    assert logged[0]["payload"]["trace_class"] == "audit"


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
    dcr_decision_app = INTEGRATION_DIR.parent / "cep/apps/DcrDecisionApp.siddhi"
    dcr_decision_source = dcr_decision_app.read_text(encoding="utf-8")
    dcr_app = INTEGRATION_DIR.parent / "cep/apps/DCRApp.siddhi"
    dcr_source = dcr_app.read_text(encoding="utf-8")

    assert 'receiver.url="http://0.0.0.0:7072/middleman"' in source
    assert "publisher.url='http://event_logs_service:5010/log'" in source
    assert "publisher.url='http://communication:5001/preparedness_decision'" in source
    assert 'receiver.url="http://0.0.0.0:7077/forecast-refreshes"' in source
    assert "WaterLevelObservationInput" not in source
    assert '"DCR" as process_engine' not in source
    assert '"DCR" as process_engine' in dcr_source
    assert 'receiver.url="http://0.0.0.0:7076/water-level-observations"' in dcr_decision_source
    assert "WaterLevelObservationInput" in dcr_decision_source
    assert "publisher.url='http://communication:5001/dcr_observation'" in dcr_decision_source
    assert 'receiver.url=\'http://0.0.0.0:7078/dcr-decision\'' in dcr_decision_source
    assert '"BPMN"' in source
    assert "forecasts_json: forecastsJson" in source
    assert "policy_json: policyJson" in source
