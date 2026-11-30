import hashlib
import json
from typing import Any, Callable

from pyzeebe.errors.message_errors import MessageAlreadyExistsError
from pyzeebe.errors.process_errors import ProcessInstanceNotFoundError
from pyzeebe.errors.pyzeebe_errors import PyZeebeError

from .state import PreparednessWarningDecision


class PreparednessEventLogger:
    """Sends preparedness audit events to Siddhi or the durable event logger."""

    _ACTIVITY_LIFECYCLES = {"started", "complete", "failed", "skipped"}

    @classmethod
    def _trace_class(cls, event, role, payload) -> str:
        if role == "police":
            return "out_of_scope"
        if event in {
            "Process and evaluate DMI forecast",
            "Determine location-specific DMI warning category",
        }:
            return (
                "activity"
                if payload.get("process_mode") in {"parent", "standalone"}
                and payload.get("lifecycle") in cls._ACTIVITY_LIFECYCLES
                else "audit"
            )
        if payload.get("lifecycle") in cls._ACTIVITY_LIFECYCLES:
            return "activity"
        return "audit"

    def __init__(
        self,
        *,
        http: Any,
        logger: Any,
        callback_url: Callable[[], str],
        event_logger_url: Callable[[], str],
        timeout: Callable[[], int],
        now: Callable[[], str],
        fallback_case_id: Callable[[Any], str],
        process_name: str,
    ) -> None:
        self._http = http
        self._logger = logger
        self._callback_url = callback_url
        self._event_logger_url = event_logger_url
        self._timeout = timeout
        self._now = now
        self._fallback_case_id = fallback_case_id
        self._process_name = process_name

    @staticmethod
    def _event_id(case_id, refresh_id, event, role, payload) -> str:
        identity = {
            "case_id": str(case_id or ""),
            "refresh_id": str(refresh_id or ""),
            "event": str(event),
            "role": str(role),
            "event_type": payload.get("event_type"),
            "lifecycle": payload.get("lifecycle"),
            "task_type": payload.get("task_type"),
            "origin": payload.get("origin"),
            "process_mode": payload.get("process_mode"),
        }
        digest = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()
        return f"poess-{digest}"

    def emit(
        self,
        event,
        case_id,
        refresh_id,
        location_id,
        payload,
        *,
        role="communication",
        error="",
        durable=False,
        required=False,
    ) -> None:
        try:
            resolved_case_id = case_id or self._fallback_case_id(refresh_id)
            event_id = (
                self._event_id(
                    resolved_case_id, refresh_id, event, role, payload
                )
                if durable
                else None
            )
            event_payload = {
                "process_name": self._process_name,
                "refresh_id": refresh_id,
                "location_id": location_id,
                **payload,
            }
            body = {
                "order_id": refresh_id or "",
                "case_id": resolved_case_id,
                "event": event,
                "process_engine": "BPMN",
                "timestamp": self._now(),
                "role": role,
                "payload": "",
                "error": error,
            }
            if event_id is not None:
                body["event_id"] = event_id
                event_payload["event_id"] = event_id
                event_payload["trace_class"] = self._trace_class(
                    event, role, payload
                )
            body["payload"] = json.dumps(event_payload, separators=(",", ":"))
            response = self._http.post(
                self._event_logger_url() if durable else self._callback_url(),
                json=body,
                timeout=self._timeout(),
            )
            response.raise_for_status()
        except (self._http.RequestException, TypeError, ValueError) as log_error:
            self._logger.exception(
                "Unable to log preparedness event %s for refresh %s",
                event,
                refresh_id,
            )
            if required:
                raise RuntimeError(
                    f"Required preparedness event {event!r} was not persisted"
                ) from log_error


class PreparednessProcessService:
    """Owns the Zeebe process start and message operations for preparedness."""

    def __init__(
        self,
        *,
        get_client: Callable[[], Any],
        get_worker: Callable[[], Any],
        run_async: Callable[[Any], Any],
        publish_message: Callable[..., Any],
        process_id: Callable[[], str],
        start_lock: Any,
    ) -> None:
        self._get_client = get_client
        self._get_worker = get_worker
        self._run_async = run_async
        self._publish_message = publish_message
        self._process_id = process_id
        self._start_lock = start_lock

    @staticmethod
    def decision_variables(
        case_id: str,
        refresh_id: str,
        decision: PreparednessWarningDecision,
        *,
        transition: str = "opened",
    ) -> dict[str, object]:
        return {
            "alertLevel": decision.alert_level.value,
            "caseId": case_id,
            "criticalLevel": decision.critical_level_cm,
            "decisionReason": decision.reason,
            "decisionStatus": "decision",
            "dmiWarningCategory": decision.dmi_warning_category,
            "categoryTimeToCriticalHours": decision.category_time_to_critical_hours,
            "categoryForecastValueCm": decision.category_forecast_value_cm,
            "forecastValueCm": decision.forecast_value_cm,
            "locationId": decision.location_id,
            "operationalPreparednessCompleted": False,
            "refreshId": refresh_id,
            "timeToCriticalHours": decision.time_to_critical_hours,
            "transition": transition,
            "waterLevel": decision.forecast_value_cm,
        }

    def start_forecast_process(
        self, variables: dict[str, object]
    ) -> str:
        with self._start_lock:
            client = self._get_client()
            if client is None or self._get_worker() is None:
                raise RuntimeError("Communication adapter is not ready")
            process_instance_key = self._run_async(
                client.run_process(
                    self._process_id(),
                    variables=variables,
                )
            )
            return str(process_instance_key)

    def publish_preparedness_decision(
        self,
        case_id: str,
        refresh_id: str,
        decision: PreparednessWarningDecision,
        transition: str = "opened",
    ) -> None:
        try:
            self._run_async(
                self._publish_message(
                    "PreparednessDecisionReceived",
                    refresh_id,
                    self.decision_variables(
                        case_id,
                        refresh_id,
                        decision,
                        transition=transition,
                    ),
                    time_to_live_in_milliseconds=60_000,
                    message_id=f"preparedness-decision-{refresh_id}",
                )
            )
        except MessageAlreadyExistsError:
            return
        except PyZeebeError as error:
            raise RuntimeError(
                "Unable to publish the preparedness decision"
            ) from error

    def publish_alert_level(
        self, case_id: str, refresh_id: str, decision: PreparednessWarningDecision
    ) -> None:
        self._run_async(
            self._publish_message(
                "AlertLevelUpdated",
                case_id,
                self.decision_variables(case_id, refresh_id, decision),
            )
        )

    def cancel_refresh_process(self, process_instance_key: str) -> None:
        client = self._get_client()
        if client is None:
            raise RuntimeError("Communication adapter is not ready")
        try:
            numeric_key = int(process_instance_key)
        except ValueError as error:
            raise RuntimeError(
                f"Invalid process instance key {process_instance_key!r}"
            ) from error

        try:
            self._run_async(client.cancel_process_instance(numeric_key))
        except ProcessInstanceNotFoundError:
            return
        except PyZeebeError as error:
            raise RuntimeError(
                f"Unable to cancel process instance {process_instance_key}"
            ) from error
