import json
from typing import Any, Callable

from .state import PreparednessWarningDecision


class PreparednessEventLogger:
    """Sends preparedness audit events to Siddhi or the durable event logger."""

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
            body = {
                "order_id": refresh_id or "",
                "case_id": case_id or self._fallback_case_id(refresh_id),
                "event": event,
                "process_engine": "BPMN",
                "timestamp": self._now(),
                "role": role,
                "payload": json.dumps(
                    {
                        "process_name": self._process_name,
                        "refresh_id": refresh_id,
                        "location_id": location_id,
                        **payload,
                    },
                    separators=(",", ":"),
                ),
                "error": error,
            }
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
        get_store: Callable[[], Any],
        run_async: Callable[[Any], Any],
        publish_message: Callable[..., Any],
        process_id: Callable[[], str],
        deployed_model_sha256: Callable[[], str | None],
        model_sha256: Callable[[], str],
        start_lock: Any,
        logger: Any,
    ) -> None:
        self._get_client = get_client
        self._get_worker = get_worker
        self._get_store = get_store
        self._run_async = run_async
        self._publish_message = publish_message
        self._process_id = process_id
        self._deployed_model_sha256 = deployed_model_sha256
        self._model_sha256 = model_sha256
        self._start_lock = start_lock
        self._logger = logger

    @staticmethod
    def decision_variables(
        case_id: str, refresh_id: str, decision: PreparednessWarningDecision
    ) -> dict[str, object]:
        return {
            "alertLevel": decision.alert_level.value,
            "caseId": case_id,
            "criticalLevel": decision.critical_level_cm,
            "decisionReason": decision.reason,
            "dmiWarningCategory": decision.dmi_warning_category,
            "categoryTimeToCriticalHours": decision.category_time_to_critical_hours,
            "categoryForecastValueCm": decision.category_forecast_value_cm,
            "forecastValueCm": decision.forecast_value_cm,
            "locationId": decision.location_id,
            "refreshId": refresh_id,
            "timeToCriticalHours": decision.time_to_critical_hours,
            "waterLevel": decision.forecast_value_cm,
        }

    def start_warning_process(
        self, case_id: str, refresh_id: str, decision: PreparednessWarningDecision
    ) -> str:
        with self._start_lock:
            client = self._get_client()
            if client is None or self._get_worker() is None:
                raise RuntimeError("Communication adapter is not ready")
            store = self._get_store()
            process_instance_key = store.process_instance_for(case_id)
            if process_instance_key is not None:
                return process_instance_key

            model_sha256 = (
                self._deployed_model_sha256() or self._model_sha256()
            )
            variables = self.decision_variables(case_id, refresh_id, decision)
            variables["operationalPreparednessCompleted"] = False
            process_id = self._process_id()
            process_instance_key = self._run_async(
                client.run_process(
                    process_id,
                    variables=variables,
                )
            )
            process_instance_key = str(process_instance_key)
            store.record_process_instance(
                case_id,
                process_instance_key,
                process_definition_id=process_id,
                model_sha256=model_sha256,
            )
            self._logger.info(
                "Started preparedness warning process %s for case %s at location %s",
                process_instance_key,
                case_id,
                decision.location_id,
            )
            return process_instance_key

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
