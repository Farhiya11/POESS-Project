import hashlib
import threading
from typing import Any, Callable

<<<<<<< HEAD
import requests

from .decision_route import PreparednessDecisionRoute
from .decisions import PreparednessDecisionHandler, PreparednessDecisionResult
from .episode_store import PreparednessEpisodeStore
from .forecast_route import PreparednessForecastRoute
=======
from .decision_route import PreparednessDecisionRoute
from .decisions import PreparednessDecisionHandler, PreparednessDecisionResult
from .episode_store import PreparednessEpisodeStore
>>>>>>> 3b72730 (Add event log service components and update project structure)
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
<<<<<<< HEAD
        forecast_input_url: Callable[[], str],
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        event_logger_url: Callable[[], str],
        timeout: Callable[[], int],
        now: Callable[[], str],
        get_client: Callable[[], Any],
        get_worker: Callable[[], Any],
        run_async: Callable[[Any], Any],
        publish_message: Callable[..., Any],
        deployed_model_sha256: Callable[[], str | None],
        schedule_completion: Callable[[dict[str, str]], None],
<<<<<<< HEAD
        read_process_status: Callable[
            [dict[str, str]], tuple[str | None, str | None, str]
        ],
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        episode_store: PreparednessEpisodeStore | None = None,
        get_episode_store: Callable[[], PreparednessEpisodeStore] | None = None,
        emit_event_callback: Callable[..., None] | None = None,
        model_fingerprint: Callable[[], str] | None = None,
<<<<<<< HEAD
=======
        start_process_callback: Callable[..., str] | None = None,
>>>>>>> 3b72730 (Add event log service components and update project structure)
        publish_alert_level_callback: Callable[..., None] | None = None,
    ) -> None:
        self._bpmn_file = bpmn_file
        self._process_id = process_id
<<<<<<< HEAD
        self._logger = app.logger
        self._http = http
        self._timeout = timeout
        self._now = now
        self._deployed_model_sha256 = deployed_model_sha256
        self._schedule_completion = schedule_completion
        self._forecast_input_url = forecast_input_url
        self._read_process_status = read_process_status
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        if get_episode_store is None:
            self._episode_store = episode_store or PreparednessEpisodeStore()
            self._get_episode_store = lambda: self._episode_store
        else:
            self._episode_store = episode_store
            self._get_episode_store = get_episode_store
        self._emit_event_callback = emit_event_callback or self.emit_event
        self._model_fingerprint = model_fingerprint or self.model_sha256
<<<<<<< HEAD
=======
        self._start_process_callback = (
            start_process_callback or self.start_warning_process
        )
>>>>>>> 3b72730 (Add event log service components and update project structure)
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
<<<<<<< HEAD
            emit_event=lambda *args, **kwargs: self.emit_event(*args, **kwargs),
=======
            emit_event=lambda *args, **kwargs: self.emit_event(*args, **kwargs)
>>>>>>> 3b72730 (Add event log service components and update project structure)
        )
        self.process_service = PreparednessProcessService(
            get_client=get_client,
            get_worker=get_worker,
<<<<<<< HEAD
            run_async=run_async,
            publish_message=publish_message,
            process_id=process_id,
            start_lock=self._lock,
=======
            get_store=self._get_episode_store,
            run_async=run_async,
            publish_message=publish_message,
            process_id=process_id,
            deployed_model_sha256=deployed_model_sha256,
            model_sha256=lambda: self._model_fingerprint(),
            start_lock=self._lock,
            logger=app.logger,
>>>>>>> 3b72730 (Add event log service components and update project structure)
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
<<<<<<< HEAD
=======
            start_process=lambda **kwargs: self._start_process_callback(
                **kwargs
            ),
>>>>>>> 3b72730 (Add event log service components and update project structure)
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
<<<<<<< HEAD
            publish_outcome=self.publish_refresh_outcome,
            trace_case_id_for_refresh=self.trace_case_id_for_refresh,
            event_context_for_refresh=self.event_context_for_refresh,
        )
        self.decision_route.register(app)
        self.forecast_route = PreparednessForecastRoute(
            logger=app.logger,
            start_refresh=self.start_forecast_refresh,
            get_refresh_status=self.refresh_status,
        )
        self.forecast_route.register(app)
=======
        )
        self.decision_route.register(app)
>>>>>>> 3b72730 (Add event log service components and update project structure)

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

<<<<<<< HEAD
    def trace_case_id_for_refresh(self, location_id: Any, refresh_id: Any) -> str:
        if isinstance(refresh_id, str) and refresh_id.strip():
            process = self.episode_store.refresh_process_for(refresh_id)
            if process is not None:
                return process["case_id"]
        return self.case_id_for_refresh(location_id, refresh_id)

=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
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

<<<<<<< HEAD
    def submit_forecast_to_siddhi(self, payload: dict[str, str]) -> None:
        response = self._http.post(
            self._forecast_input_url(),
            json=payload,
            timeout=self._timeout(),
        )
        response.raise_for_status()

    def start_forecast_refresh(
        self,
        refresh_id: str,
        location_id: str,
        forecasts_json: str,
        policy_json: str,
        *,
        simulation_id: str | None = None,
    ) -> dict[str, str]:
        if simulation_id is not None and (
            not simulation_id.strip() or len(simulation_id) > 128
        ):
            raise ValueError(
                "simulation_id must be a non-empty string of at most 128 characters"
            )
        event_origin = "simulation" if simulation_id is not None else "dmi"
        with self._lock:
            existing = self.episode_store.refresh_process_for(refresh_id)
            if existing is not None:
                if (
                    simulation_id is not None
                    and existing.get("simulation_id") != simulation_id
                ):
                    raise ValueError(
                        "refresh_id is already registered for another simulation"
                    )
                existing_outcome = (
                    self.episode_store.refresh_outcome_for(refresh_id) or {}
                )
                return {
                    "refresh_id": refresh_id,
                    "process_instance_key": existing["process_instance_key"],
                    "case_id": existing["case_id"],
                    "location_id": existing["location_id"],
                    "simulation_id": existing.get("simulation_id", ""),
                    "process_mode": existing.get("process_mode", "parent"),
                    "submission_status": existing_outcome.get(
                        "submission_status", "submitted"
                    ),
                }

            process_mode = "parent"
            simulation_parent = (
                self.episode_store.simulation_process_for(simulation_id)
                if simulation_id is not None
                else None
            )
            if simulation_parent is not None:
                if simulation_parent["location_id"] != location_id:
                    raise ValueError(
                        "simulation_id is already registered for another location"
                    )
                if self.episode_store.case_id_for(location_id) != simulation_parent[
                    "case_id"
                ]:
                    raise RuntimeError(
                        "simulation has no active preparedness episode to reuse"
                    )
                process_mode = "shared"
                case_id = simulation_parent["case_id"]
                process_instance_key = simulation_parent["process_instance_key"]
            else:
                case_id = self.refresh_case_id(refresh_id)
                variables = {
                    "alertLevel": "NONE",
                    "caseId": case_id,
                    "decisionStatus": "pending",
                    "locationId": location_id,
                    "operationalPreparednessCompleted": False,
                    "refreshId": refresh_id,
                    "transition": "pending",
                }
                process_instance_key = self.process_service.start_forecast_process(
                    variables
                )
            event_context = {
                "origin": event_origin,
                "process_mode": process_mode,
            }
            self.episode_store.record_refresh_process(
                refresh_id,
                process_instance_key,
                case_id,
                location_id,
                simulation_id=simulation_id,
                process_mode=process_mode,
            )
            self.episode_store.record_refresh_outcome(
                refresh_id,
                {
                    "decision_status": "pending",
                    "message_published": False,
                    "submission_status": "pending",
                    "status": "processing",
                },
            )

        self.emit_event(
            "DMI forecast refresh received",
            case_id,
            refresh_id,
            location_id,
            {"event_type": "refresh_received", **event_context},
            role="DMI",
            durable=True,
        )
        try:
            self.emit_event(
                "Process and evaluate DMI forecast",
                case_id,
                refresh_id,
                location_id,
                {
                    "event_type": "forecast_evaluation",
                    "lifecycle": "started",
                    **event_context,
                },
                role="KDI",
                durable=True,
                required=True,
            )
        except RuntimeError:
            self._cancel_refresh_without_trace_completion(
                refresh_id,
                process_instance_key,
                "evaluation_trace_failed",
            )
            raise

        try:
            self.submit_forecast_to_siddhi(
                {
                    "refresh_id": refresh_id,
                    "location_id": location_id,
                    "forecasts_json": forecasts_json,
                    "policy_json": policy_json,
                }
            )
        except requests.RequestException:
            self._logger.exception(
                "Unable to submit DMI forecast refresh %s to Siddhi",
                refresh_id,
            )
            failed_outcome = (
                self.episode_store.refresh_outcome_for(refresh_id) or {}
            )
            failed_outcome["submission_status"] = "failed"
            self.episode_store.record_refresh_outcome(
                refresh_id, failed_outcome
            )
            try:
                self.emit_event(
                    "Process and evaluate DMI forecast",
                    case_id,
                    refresh_id,
                    location_id,
                    {
                        "event_type": "forecast_evaluation",
                        "lifecycle": "failed",
                        "status": "submission_failed",
                        **event_context,
                    },
                    role="KDI",
                    error="forecast_submission_failed",
                    durable=True,
                    required=True,
                )
            except RuntimeError:
                self._cancel_refresh_without_trace_completion(
                    refresh_id,
                    process_instance_key,
                    "submission_failure_trace_failed",
                )
                raise

            self.publish_refresh_outcome(
                refresh_id,
                "error",
                {
                    "body": {
                        "status": "submission_failed",
                        "location_id": location_id,
                        "reason": "forecast_submission_failed",
                    }
                },
            )
            return {
                "refresh_id": refresh_id,
                "process_instance_key": process_instance_key,
                "case_id": case_id,
                "location_id": location_id,
                "submission_status": "failed",
            }

        submitted_outcome = (
            self.episode_store.refresh_outcome_for(refresh_id) or {}
        )
        submitted_outcome["submission_status"] = "submitted"
        self.episode_store.record_refresh_outcome(refresh_id, submitted_outcome)
        self.emit_event(
            "DMI forecast submitted to Siddhi",
            case_id,
            refresh_id,
            location_id,
            {"event_type": "forecast_submitted", **event_context},
            role="communication",
            durable=True,
        )
        return {
            "refresh_id": refresh_id,
            "process_instance_key": process_instance_key,
            "case_id": case_id,
            "location_id": location_id,
            "simulation_id": simulation_id or "",
            "process_mode": process_mode,
            "submission_status": "submitted",
        }

    def event_context_for_refresh(self, refresh_id: Any) -> dict[str, str]:
        process = (
            self.episode_store.refresh_process_for(refresh_id)
            if isinstance(refresh_id, str) and refresh_id
            else None
        )
        is_simulation = bool(process and process.get("simulation_id"))
        return {
            "origin": "simulation" if is_simulation else "dmi",
            "process_mode": (
                process.get("process_mode", "parent")
                if process is not None
                else "parent"
            ),
        }

    def refresh_status(self, refresh_id: str) -> dict[str, Any] | None:
        process = self.episode_store.refresh_process_for(refresh_id)
        if process is None:
            return None
        outcome = self.episode_store.refresh_outcome_for(refresh_id) or {
            "decision_status": "pending",
            "submission_status": "pending",
            "status": "processing",
        }
        process_state, completed_at, observation = self._read_process_status(
            process
        )
        return {
            "refresh_id": refresh_id,
            "process_instance_key": process["process_instance_key"],
            "case_id": process["case_id"],
            "location_id": process["location_id"],
            "simulation_id": process.get("simulation_id"),
            "process_mode": process.get("process_mode", "parent"),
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
        process = self.episode_store.refresh_process_for(refresh_id)
        if process is None:
            raise RuntimeError(
                f"No parent process is registered for refresh {refresh_id}"
            )
        current = self.episode_store.refresh_outcome_for(refresh_id) or {}
        if current.get("message_published") or current.get("process_cancelled"):
            return

        body = outcome.get("body")
        if not isinstance(body, dict):
            body = outcome
        decision = outcome.get("decision")
        if not isinstance(decision, dict):
            decision = {}
        transition = body.get("transition")
        if not isinstance(transition, str):
            transition = "error" if decision_status != "decision" else "none"
        case_id = process["case_id"]
        location_id = body.get("location_id") or decision.get("location_id")
        if not isinstance(location_id, str) or not location_id:
            location_id = process["location_id"]
        variables = {
            "alertLevel": body.get("alert_level", "NONE"),
            "caseId": case_id,
            "decisionReason": (
                body.get("reason")
                or decision.get("reason")
                or decision_status
            ),
            "decisionStatus": decision_status,
            "dmiWarningCategory": (
                body.get("dmi_warning_category")
                or decision.get("dmi_warning_category")
                or "NONE"
            ),
            "forecastValueCm": body.get("forecast_value_cm"),
            "locationId": location_id,
            "refreshId": refresh_id,
            "timeToCriticalHours": body.get("time_to_critical_hours"),
            "transition": transition,
        }
        stored_outcome = {
            "decision_status": decision_status,
            "decision": body,
            "message_published": False,
            "submission_status": current.get("submission_status", "submitted"),
            "status": body.get("status", decision_status),
            "transition": transition,
            "variables": variables,
        }
        self.episode_store.record_refresh_outcome(refresh_id, stored_outcome)
        if decision_status != "decision":
            self.process_service.cancel_refresh_process(
                process["process_instance_key"]
            )
            stored_outcome["process_cancelled"] = True
            self.episode_store.record_refresh_outcome(
                refresh_id, stored_outcome
            )
            self._schedule_refresh_completion(refresh_id, process)
            return

        if process.get("process_mode") == "shared":
            stored_outcome["message_published"] = True
            self.episode_store.record_refresh_outcome(refresh_id, stored_outcome)
            return

        self.process_service.publish_refresh_decision(refresh_id, variables)
        stored_outcome["message_published"] = True
        self.episode_store.record_refresh_outcome(refresh_id, stored_outcome)

        if transition != "opened":
            self._schedule_refresh_completion(refresh_id, process)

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
=======
    def start_warning_process(
        self, case_id: str, refresh_id: str, decision: PreparednessWarningDecision
    ) -> str:
        return self.process_service.start_warning_process(
            case_id, refresh_id, decision
        )
>>>>>>> 3b72730 (Add event log service components and update project structure)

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
<<<<<<< HEAD
        result = self.decision_handler.handle(decision, refresh_id, raw_payload)
        if result.body.get("status") == "duplicate":
            stored = self.episode_store.refresh_outcome_for(refresh_id)
            if stored is not None and not stored.get("message_published"):
                process = self.episode_store.refresh_process_for(refresh_id)
                if process is not None and process.get("process_mode") == "shared":
                    stored["message_published"] = True
                    self.episode_store.record_refresh_outcome(refresh_id, stored)
                else:
                    variables = stored.get("variables")
                    if isinstance(variables, dict):
                        self.process_service.publish_refresh_decision(
                            refresh_id, variables
                        )
                        stored["message_published"] = True
                        self.episode_store.record_refresh_outcome(refresh_id, stored)
                        if stored.get("transition") != "opened" and process is not None:
                            self._schedule_refresh_completion(refresh_id, process)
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
=======
        return self.decision_handler.handle(decision, refresh_id, raw_payload)
>>>>>>> 3b72730 (Add event log service components and update project structure)
