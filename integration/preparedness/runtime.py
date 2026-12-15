import hashlib
import threading
from typing import Any, Callable

from .decision_route import PreparednessDecisionRoute
from .decisions import PreparednessDecisionHandler, PreparednessDecisionResult
from .episode_store import PreparednessEpisodeStore
from .forecast_route import PreparednessForecastRoute
from .services import PreparednessEventLogger, PreparednessProcessService
from .state import PreparednessWarningDecision
from .tasks import PreparednessTaskHandlers


class PreparednessWorkflow:
    """Composes the preparedness decision, process, task, and audit services."""

    def __init__(
        self,
        app: Any,
        *,
        http: Any,
        bpmn_file: str,
        process_id: Callable[[], str],
        process_name: str,
        callback_url: Callable[[], str],
        event_logger_url: Callable[[], str],
        timeout: Callable[[], int],
        now: Callable[[], str],
        get_client: Callable[[], Any],
        get_worker: Callable[[], Any],
        run_async: Callable[[Any], Any],
        publish_message: Callable[..., Any],
        deployed_model_sha256: Callable[[], str | None],
        schedule_completion: Callable[[dict[str, str]], None],
        read_process_status: Callable[
            [dict[str, str]], tuple[str | None, str | None, str]
        ],
        episode_store: PreparednessEpisodeStore | None = None,
        get_episode_store: Callable[[], PreparednessEpisodeStore] | None = None,
        emit_event_callback: Callable[..., None] | None = None,
        model_fingerprint: Callable[[], str] | None = None,
        publish_alert_level_callback: Callable[..., None] | None = None,
    ) -> None:
        self._bpmn_file = bpmn_file
        self._process_id = process_id
        self._logger = app.logger
        self._timeout = timeout
        self._now = now
        self._deployed_model_sha256 = deployed_model_sha256
        self._schedule_completion = schedule_completion
        self._read_process_status = read_process_status
        if get_episode_store is None:
            self._episode_store = episode_store or PreparednessEpisodeStore()
            self._get_episode_store = lambda: self._episode_store
        else:
            self._episode_store = episode_store
            self._get_episode_store = get_episode_store
        self._emit_event_callback = emit_event_callback or self.emit_event
        self._model_fingerprint = model_fingerprint or self.model_sha256
        self._publish_alert_level_callback = (
            publish_alert_level_callback or self.publish_alert_level
        )
        self._lock = threading.RLock()
        self.event_logger = PreparednessEventLogger(
            http=http,
            logger=app.logger,
            callback_url=callback_url,
            event_logger_url=event_logger_url,
            timeout=timeout,
            now=now,
            fallback_case_id=self.refresh_case_id,
            process_name=process_name,
        )
        self.task_handlers = PreparednessTaskHandlers(
            emit_event=lambda *args, **kwargs: self.emit_event(*args, **kwargs),
        )
        self.process_service = PreparednessProcessService(
            get_client=get_client,
            get_worker=get_worker,
            run_async=run_async,
            publish_message=publish_message,
            process_id=process_id,
            start_lock=self._lock,
        )
        self.decision_handler = PreparednessDecisionHandler(
            get_store=self._get_episode_store,
            logger=app.logger,
            lock=self._lock,
            emit_event=lambda *args, **kwargs: self._emit_event_callback(
                *args, **kwargs
            ),
            now=now,
            model_sha256=lambda: self._model_fingerprint(),
            schedule_completion=schedule_completion,
            start_process=lambda case_id, refresh_id, decision, transition: (
                self.process_service.start_forecast_process(
                    self.process_service.decision_variables(
                        case_id,
                        refresh_id,
                        decision,
                        transition=transition,
                    )
                )
            ),
            publish_preparedness_decision=lambda *args, **kwargs: (
                self.process_service.publish_preparedness_decision(
                    *args, **kwargs
                )
            ),
            publish_alert_level=lambda *args, **kwargs: (
                self._publish_alert_level_callback(*args, **kwargs)
            ),
            process_definition_id=process_id(),
        )
        self.decision_route = PreparednessDecisionRoute(
            logger=app.logger,
            emit_event=lambda *args, **kwargs: self._emit_event_callback(
                *args, **kwargs
            ),
            case_id_for_refresh=self.case_id_for_refresh,
            handle_decision=self.handle_decision,
            publish_outcome=self.publish_refresh_outcome,
            trace_case_id_for_refresh=self.trace_case_id_for_refresh,
            event_context_for_refresh=self.event_context_for_refresh,
        )
        self.decision_route.register(app)
        self.forecast_route = PreparednessForecastRoute(
            get_refresh_status=self.refresh_status,
        )
        self.forecast_route.register(app)

    @property
    def episode_store(self) -> PreparednessEpisodeStore:
        return self._get_episode_store()

    def model_sha256(self) -> str:
        digest = hashlib.sha256()
        with open(self._bpmn_file, "rb") as model_file:
            for chunk in iter(lambda: model_file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def refresh_case_id(refresh_id: Any) -> str:
        return f"preparedness-refresh-{refresh_id or 'unknown'}"

    def case_id_for_refresh(self, location_id: Any, refresh_id: Any) -> str:
        if isinstance(location_id, str) and location_id.strip():
            active_case_id = self.episode_store.case_id_for(location_id)
            if active_case_id is not None:
                return active_case_id
        return self.refresh_case_id(refresh_id)

    def trace_case_id_for_refresh(self, location_id: Any, refresh_id: Any) -> str:
        if isinstance(refresh_id, str) and refresh_id.strip():
            process = self.episode_store.refresh_process_for(refresh_id)
            if process is not None:
                return process["case_id"]
        return self.case_id_for_refresh(location_id, refresh_id)

    def emit_event(
        self,
        event: Any,
        case_id: Any,
        refresh_id: Any,
        location_id: Any,
        payload: Any,
        *,
        role: str = "communication",
        error: str = "",
        durable: bool = False,
        required: bool = False,
    ) -> None:
        self.event_logger.emit(
            event,
            case_id,
            refresh_id,
            location_id,
            payload,
            role=role,
            error=error,
            durable=durable,
            required=required,
        )

    def event_context_for_refresh(self, refresh_id: Any) -> dict[str, str]:
        process = (
            self.episode_store.refresh_process_for(refresh_id)
            if isinstance(refresh_id, str) and refresh_id
            else None
        )
        return {
            "origin": "dmi",
            "process_mode": (
                process.get("process_mode", "parent")
                if process is not None
                else "none"
            ),
        }

    def refresh_status(self, refresh_id: str) -> dict[str, Any] | None:
        process = self.episode_store.refresh_process_for(refresh_id)
        outcome = self.episode_store.refresh_outcome_for(refresh_id)
        if process is None and outcome is None:
            return None
        outcome = outcome or {
            "decision_status": "pending",
            "status": "processing",
        }
        process_state, completed_at, observation = (
            self._read_process_status(process)
            if process is not None
            else (None, None, "")
        )
        return {
            "refresh_id": refresh_id,
            "process_instance_key": (
                process.get("process_instance_key")
                if process is not None
                else outcome.get("process_instance_key")
            ),
            "case_id": (
                process.get("case_id")
                if process is not None
                else outcome.get("case_id")
            ),
            "location_id": (
                process.get("location_id")
                if process is not None
                else outcome.get("location_id")
            ),
            "process_mode": (
                process.get("process_mode")
                if process is not None
                else outcome.get("process_mode", "none")
            ),
            "process_state": process_state,
            "completed_at": completed_at,
            "process_observation": observation,
            **outcome,
        }

    def publish_refresh_outcome(
        self,
        refresh_id: str,
        decision_status: str,
        outcome: dict[str, Any],
    ) -> None:
        body = outcome.get("body")
        if not isinstance(body, dict):
            body = outcome
        decision = outcome.get("decision")
        if not isinstance(decision, dict):
            decision = {}
        process = self.episode_store.refresh_process_for(refresh_id)
        transition = body.get("transition", "none")
        stored_outcome: dict[str, Any] = {
            "decision_status": decision_status,
            "decision": body,
            "status": body.get("status", decision_status),
            "transition": transition,
            "location_id": body.get("location_id") or decision.get("location_id"),
            "case_id": body.get("case_id"),
            "process_instance_key": body.get("process_instance_key"),
            "process_mode": body.get("process_mode", "none"),
        }
        if process is not None:
            stored_outcome.update(
                case_id=process["case_id"],
                location_id=process["location_id"],
                process_instance_key=process["process_instance_key"],
                process_mode=process.get("process_mode", "parent"),
            )
        alert_level = body.get("alert_level", decision.get("alert_level", "NONE"))
        stored_outcome["variables"] = {
            "alertLevel": alert_level,
            "caseId": stored_outcome.get("case_id"),
            "decisionReason": body.get("reason") or decision.get("reason"),
            "decisionStatus": decision_status,
            "dmiWarningCategory": body.get(
                "dmi_warning_category",
                decision.get("dmi_warning_category", "NONE"),
            ),
            "forecastValueCm": body.get(
                "forecast_value_cm", decision.get("forecast_value_cm")
            ),
            "locationId": stored_outcome.get("location_id"),
            "refreshId": refresh_id,
            "timeToCriticalHours": body.get(
                "time_to_critical_hours",
                decision.get("time_to_critical_hours"),
            ),
            "transition": transition,
        }
        self.episode_store.record_refresh_outcome(refresh_id, stored_outcome)

    def _cancel_refresh_without_trace_completion(
        self,
        refresh_id: str,
        process_instance_key: str,
        status: str,
    ) -> None:
        outcome = self.episode_store.refresh_outcome_for(refresh_id) or {}
        outcome.update(
            {
                "decision_status": "error",
                "status": status,
                "trace_completion_blocked": True,
            }
        )
        if outcome.get("submission_status") == "pending":
            outcome["submission_status"] = "failed"
        self.episode_store.record_refresh_outcome(refresh_id, outcome)
        self.process_service.cancel_refresh_process(process_instance_key)
        outcome["process_cancelled"] = True
        self.episode_store.record_refresh_outcome(refresh_id, outcome)

    def _schedule_refresh_completion(
        self, refresh_id: str, process: dict[str, str]
    ) -> None:
        completion = self.episode_store.begin_refresh_trace_completion(
            process["case_id"],
            process["process_instance_key"],
            self._location_for_refresh(refresh_id),
            self._process_id(),
            self._deployed_model_sha256() or self._model_fingerprint(),
            refresh_id,
            self._now(),
        )
        self._schedule_completion(completion)

    def _location_for_refresh(self, refresh_id: str) -> str:
        outcome = self.episode_store.refresh_outcome_for(refresh_id) or {}
        variables = outcome.get("variables")
        if isinstance(variables, dict):
            location_id = variables.get("locationId")
            if isinstance(location_id, str) and location_id:
                return location_id
        process = self.episode_store.refresh_process_for(refresh_id)
        if process is not None:
            return process["location_id"]
        raise RuntimeError(f"No location is registered for refresh {refresh_id}")

    def publish_alert_level(
        self, case_id: str, refresh_id: str, decision: PreparednessWarningDecision
    ) -> None:
        self.process_service.publish_alert_level(case_id, refresh_id, decision)

    def handle_decision(
        self,
        decision: PreparednessWarningDecision,
        refresh_id: str,
        raw_payload: dict[str, Any] | None = None,
    ) -> PreparednessDecisionResult:
        result = self.decision_handler.handle(decision, refresh_id, raw_payload)
        if result.body.get("status") == "duplicate":
            stored = self.episode_store.refresh_outcome_for(refresh_id)
            if stored is not None:
                self.episode_store.record_refresh_outcome(refresh_id, stored)
            return result

        decision_status = "decision" if result.status_code < 400 else "error"
        self.publish_refresh_outcome(
            refresh_id,
            decision_status,
            {
                "body": result.body,
                "decision": raw_payload or {},
            },
        )
        return result
