import math
from dataclasses import dataclass, replace
from typing import Any, Callable

import grpc

from .state import (
    DMI_WARNING_CATEGORIES,
    PREPAREDNESS_LEVEL_RANK,
    AlertLevel,
    PreparednessWarningDecision,
)


def _finite_number(payload: dict[str, Any], field: str) -> float | None:
    value = payload.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number or null")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{field} must be a finite number or null") from error
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number or null")
    return number


def parse_preparedness_decision(
    payload: dict[str, Any],
) -> PreparednessWarningDecision:
    location_id = payload.get("location_id")
    refresh_id = payload.get("refresh_id")
    reason = payload.get("reason")
    if not all(
        isinstance(value, str) and value.strip()
        for value in (location_id, refresh_id, reason)
    ):
        raise ValueError("location_id, refresh_id, and reason are required")

    try:
        alert_level = AlertLevel(payload.get("alert_level"))
    except (TypeError, ValueError) as error:
        raise ValueError("alert_level is invalid") from error

    category = payload.get("dmi_warning_category")
    if not isinstance(category, str) or category not in DMI_WARNING_CATEGORIES:
        raise ValueError("dmi_warning_category is invalid")

    evidence = {
        field: _finite_number(payload, field)
        for field in (
            "time_to_critical_hours",
            "forecast_value_cm",
            "critical_level_cm",
            "category_time_to_critical_hours",
            "category_forecast_value_cm",
        )
    }
    if evidence["critical_level_cm"] is None:
        raise ValueError("critical_level_cm is required for a decision")
    if alert_level is AlertLevel.NONE:
        if (
            evidence["time_to_critical_hours"] is not None
            or evidence["forecast_value_cm"] is not None
            or category != "NONE"
        ):
            raise ValueError("NONE decisions cannot contain warning evidence")
    elif (
        evidence["time_to_critical_hours"] is None
        or evidence["forecast_value_cm"] is None
    ):
        raise ValueError("preparedness decisions require forecast evidence")
    elif (
        category == "NONE"
        or evidence["category_time_to_critical_hours"] is None
        or evidence["category_forecast_value_cm"] is None
    ):
        raise ValueError("active warning decisions require DMI category evidence")

    return PreparednessWarningDecision(
        location_id=location_id.strip(),
        alert_level=alert_level,
        time_to_critical_hours=evidence["time_to_critical_hours"],
        forecast_value_cm=evidence["forecast_value_cm"],
        critical_level_cm=evidence["critical_level_cm"],
        dmi_warning_category=category,
        category_time_to_critical_hours=evidence[
            "category_time_to_critical_hours"
        ],
        category_forecast_value_cm=evidence["category_forecast_value_cm"],
        reason=reason,
    )


@dataclass(frozen=True)
class PreparednessDecisionResult:
    body: dict[str, Any]
    status_code: int


class PreparednessDecisionHandler:
    """Applies validated preparedness decisions to episode and process state."""

    def __init__(
        self,
        *,
        get_store: Callable[[], Any],
        logger: Any,
        lock: Any,
        emit_event: Callable[..., None],
        now: Callable[[], str],
        model_sha256: Callable[[], str],
        schedule_completion: Callable[[dict[str, str]], None],
        start_process: Callable[
            [str, str, PreparednessWarningDecision, str], str
        ],
        publish_preparedness_decision: Callable[
            [str, str, PreparednessWarningDecision, str], None
        ],
        publish_alert_level: Callable[..., None],
        process_definition_id: str,
    ) -> None:
        self._get_store = get_store
        self._store: Any = None
        self._logger = logger
        self._lock = lock
        self._emit_event = emit_event
        self._now = now
        self._model_sha256 = model_sha256
        self._schedule_completion = schedule_completion
        self._start_process = start_process
        self._publish_preparedness_decision = publish_preparedness_decision
        self._publish_alert_level = publish_alert_level
        self._process_definition_id = process_definition_id

    def handle(
        self,
        decision: PreparednessWarningDecision,
        refresh_id: str,
        raw_payload: dict[str, Any] | None = None,
    ):
        with self._lock:
            self._store = self._get_store()
            location_id = decision.location_id
            audit_payload = raw_payload if isinstance(raw_payload, dict) else {}
            if self._store.has_processed_refresh(location_id, refresh_id):
                return self._handle_duplicate(
                    location_id, refresh_id, audit_payload
                )

            previous_case_id = self._store.case_id_for(location_id)
            refresh_process = self._store.refresh_process_for(refresh_id)
            is_opening_refresh = (
                refresh_process is not None
                and refresh_process.get("process_mode") == "parent"
            )
            origin = audit_payload.get("origin")
            if origin not in {"dmi", "simulation"}:
                origin = "dmi"
            event_context = {
                "origin": origin,
                "process_mode": (
                    refresh_process["process_mode"]
                    if refresh_process is not None
                    and refresh_process.get("process_mode")
                    in {"parent", "standalone"}
                    else (
                        "parent"
                        if previous_case_id is None
                        and decision.alert_level is not AlertLevel.NONE
                        else "standalone"
                        if previous_case_id is None
                        else "shared"
                    )
                ),
            }
            case_id = (
                refresh_process["case_id"]
                if refresh_process is not None
                else previous_case_id or _refresh_case_id(refresh_id)
            )
            self._emit_event(
                "Process and evaluate DMI forecast",
                case_id,
                refresh_id,
                location_id,
                {
                    "event_type": "forecast_evaluated",
                    "lifecycle": "complete",
                    "alert_level": decision.alert_level.value,
                    "forecast_value_cm": decision.forecast_value_cm,
                    "time_to_critical_hours": decision.time_to_critical_hours,
                    "critical_level_cm": decision.critical_level_cm,
                    "reason": decision.reason,
                    **event_context,
                },
                role="KDI",
                durable=True,
                required=True,
            )
            self._emit_event(
                "Determine location-specific DMI warning category",
                case_id,
                refresh_id,
                location_id,
                {
                    "event_type": "dmi_warning_category_determined",
                    "lifecycle": "complete",
                    "dmi_warning_category": decision.dmi_warning_category,
                    "forecast_value_cm": decision.category_forecast_value_cm,
                    "time_to_critical_hours": (
                        decision.category_time_to_critical_hours
                    ),
                    "critical_level_cm": decision.critical_level_cm,
                    **event_context,
                },
                role="KDI",
                durable=True,
                required=True,
            )
            if decision.alert_level is AlertLevel.NONE:
                return self._handle_clear(
                    decision, refresh_id, audit_payload, previous_case_id
                )
            return self._handle_warning(
                decision,
                refresh_id,
                audit_payload,
                previous_case_id,
                is_opening_refresh,
            )

    def _handle_duplicate(self, location_id, refresh_id, audit_payload):
        case_id = self._store.case_id_for(location_id) or _refresh_case_id(refresh_id)
        self._emit_event(
            "PreparednessRefreshDuplicate",
            case_id,
            refresh_id,
            location_id,
            {"event_type": "duplicate", "decision": audit_payload},
        )
        return PreparednessDecisionResult(
            body={
                "status": "duplicate",
                "location_id": location_id,
                "refresh_id": refresh_id,
            },
            status_code=200,
        )

    def _handle_clear(self, decision, refresh_id, audit_payload, previous_case_id):
        location_id = decision.location_id
        previous_level = (
            self._store.alert_level_for(previous_case_id)
            if previous_case_id is not None
            else None
        )
        refresh_case_id = _refresh_case_id(refresh_id)
        case_id = previous_case_id or refresh_case_id
        self._emit_event(
            "PreparednessRefreshEvaluated",
            refresh_case_id,
            refresh_id,
            location_id,
            {
                "event_type": "evaluated",
                "status": "decision",
                "transition": "clear" if previous_case_id else "none",
                "decision": audit_payload,
            },
            durable=previous_case_id is not None,
        )

        process_key = (
            self._store.process_instance_for(previous_case_id)
            if previous_case_id is not None
            else None
        )
        if process_key is None and previous_case_id is None:
            refresh_process = self._store.refresh_process_for(refresh_id)
            try:
                if refresh_process is None:
                    process_key = self._start_process(
                        case_id, refresh_id, decision, "none"
                    )
                    self._store.record_refresh_process(
                        refresh_id,
                        process_key,
                        case_id,
                        location_id,
                        process_mode="standalone",
                    )
                elif refresh_process.get("process_mode") == "standalone":
                    case_id = refresh_process["case_id"]
                    process_key = refresh_process["process_instance_key"]
                else:
                    raise RuntimeError(
                        "No-warning refresh is already associated with another process"
                    )
                self._publish_preparedness_decision(
                    case_id, refresh_id, decision, "none"
                )
            except (grpc.RpcError, RuntimeError, TimeoutError, ValueError):
                self._logger.exception(
                    "Unable to start or notify no-warning process for refresh %s",
                    refresh_id,
                )
                return PreparednessDecisionResult(
                    body={
                        "error": "No-warning process could not be started",
                        "case_id": case_id,
                        "refresh_id": refresh_id,
                    },
                    status_code=503,
                )
        if process_key is not None and previous_case_id is not None:
            try:
                self._store.record_refresh_process(
                    refresh_id,
                    process_key,
                    previous_case_id,
                    location_id,
                    process_mode="shared",
                )
                self._publish_alert_level(previous_case_id, refresh_id, decision)
            except (grpc.RpcError, RuntimeError, TimeoutError):
                return self._clear_delivery_error(previous_case_id, refresh_id)

        pending_completion = None
        if previous_case_id is not None:
            if process_key is None:
                self._emit_event(
                    "PreparednessEpisodeCleared",
                    previous_case_id,
                    refresh_id,
                    location_id,
                    {
                        "event_type": "episode_cleared",
                        "previous_alert_level": (
                            previous_level.value if previous_level else None
                        ),
                        "decision": audit_payload,
                    },
                )
            else:
                try:
                    pending_completion = self._record_trace_completion(
                        previous_case_id,
                        process_key,
                        location_id,
                        refresh_id,
                        previous_level,
                        audit_payload,
                    )
                except (OSError, RuntimeError, ValueError):
                    self._logger.exception(
                        "Unable to durably record completion request for case %s",
                        previous_case_id,
                    )
                    return PreparednessDecisionResult(
                        body={
                            "error": "Trace completion could not be recorded",
                            "case_id": previous_case_id,
                            "process_instance_key": process_key,
                            "process_mode": "shared" if previous_case_id else "none",
                            "refresh_id": refresh_id,
                        },
                        status_code=503,
                    )

        if pending_completion is None:
            try:
                self._store.clear_episode_and_record_refresh(location_id, refresh_id)
            except (RuntimeError, ValueError):
                self._logger.exception("Unable to persist cleared preparedness state")
                return PreparednessDecisionResult(
                    body={"error": "Alert state is unavailable"},
                    status_code=503,
                )
        else:
            self._schedule_completion(pending_completion)

        return PreparednessDecisionResult(
            body={
                "status": "clear",
                "transition": "cleared" if previous_case_id else "none",
                "alert_level": AlertLevel.NONE.value,
                "dmi_warning_category": decision.dmi_warning_category,
                "case_id": (
                    previous_case_id
                    if previous_case_id is not None
                    else case_id if process_key is not None else None
                ),
                "process_instance_key": process_key,
                "process_mode": (
                    "shared"
                    if previous_case_id is not None and process_key is not None
                    else "standalone"
                    if process_key is not None
                    else "none"
                ),
                "refresh_id": refresh_id,
                "time_to_critical_hours": None,
                "forecast_value_cm": None,
                "reason": decision.reason,
            },
            status_code=200,
        )

    def _clear_delivery_error(self, case_id, refresh_id):
        self._logger.exception(
            "Unable to clear preparedness warning process for case %s", case_id
        )
        return PreparednessDecisionResult(
            body={
                "error": "Alert-clear update could not be delivered",
                "case_id": case_id,
                "refresh_id": refresh_id,
            },
            status_code=503,
        )

    def _record_trace_completion(
        self,
        case_id,
        process_key,
        location_id,
        refresh_id,
        previous_level,
        audit_payload,
    ):
        process_model = self._store.process_model_for(case_id)
        process_definition_id = process_model.get(
            "process_definition_id", self._process_definition_id
        )
        model_sha256 = process_model.get("model_sha256") or self._model_sha256()
        self._emit_event(
            "PreparednessEpisodeCleared",
            case_id,
            refresh_id,
            location_id,
            {
                "event_type": "episode_cleared",
                "previous_alert_level": (
                    previous_level.value if previous_level else None
                ),
                "process_instance_key": process_key,
                "process_definition_id": process_definition_id,
                "model_sha256": model_sha256,
                "decision": audit_payload,
            },
            durable=True,
            required=True,
        )
        return self._store.begin_trace_completion(
            case_id,
            process_key,
            location_id,
            process_definition_id,
            model_sha256,
            refresh_id,
            self._now(),
        )

    def _handle_warning(
        self,
        decision,
        refresh_id,
        audit_payload,
        previous_case_id,
        is_opening_refresh,
    ):
        location_id = decision.location_id
        try:
            case_id = self._store.update_episode(
                location_id,
                True,
                new_case_id=(
                    _refresh_case_id(refresh_id)
                    if previous_case_id is None
                    else None
                ),
            )
            if case_id is None:
                raise RuntimeError("Unable to create alert episode")
            self._emit_event(
                "PreparednessRefreshEvaluated",
                _refresh_case_id(refresh_id),
                refresh_id,
                location_id,
                {
                    "event_type": "evaluated",
                    "status": "decision",
                    "decision": audit_payload,
                },
            )

            previous_level = self._store.alert_level_for(case_id)
            previous_category = self._store.dmi_warning_category_for(case_id)
            decision = self._retain_higher_level(decision, previous_level)
            process_key = self._start_or_update_process(
                case_id,
                refresh_id,
                decision,
                previous_level,
                previous_category,
            )
            self._store.record_processed_refresh(location_id, refresh_id)
        except RuntimeError:
            self._logger.exception(
                "Unable to update preparedness warning state or process"
            )
            return PreparednessDecisionResult(
                body={"error": "Alert state or process is unavailable"},
                status_code=503,
            )
        except (grpc.RpcError, TimeoutError):
            self._logger.exception(
                "Unable to update preparedness warning process for case %s", case_id
            )
            return PreparednessDecisionResult(
                body={
                    "error": "Preparedness-level update could not be delivered",
                    "case_id": case_id,
                    "refresh_id": refresh_id,
                },
                status_code=503,
            )

        transition = (
            "opened"
            if is_opening_refresh or previous_case_id is None
            else self._warning_transition(
                previous_case_id, previous_level, decision
            )
        )
        process_mode = "parent" if transition == "opened" else "shared"
        self._emit_event(
            {
                "opened": "PreparednessEpisodeOpened",
                "escalated": "PreparednessEpisodeEscalated",
                "continued": "PreparednessEpisodeContinued",
            }[transition],
            case_id,
            refresh_id,
            location_id,
            {
                "event_type": "episode_transition",
                "transition": transition,
                "previous_alert_level": (
                    previous_level.value if previous_level is not None else None
                ),
                "previous_dmi_warning_category": previous_category,
                "alert_level": decision.alert_level.value,
                "dmi_warning_category": decision.dmi_warning_category,
                "process_instance_key": process_key,
                "process_mode": process_mode,
                "decision": audit_payload,
            },
        )
        return PreparednessDecisionResult(
            body={
                "status": "warning",
                "transition": transition,
                "alert_level": decision.alert_level.value,
                "dmi_warning_category": decision.dmi_warning_category,
                "case_id": case_id,
                "process_instance_key": process_key,
                "process_mode": process_mode,
                "refresh_id": refresh_id,
                "time_to_critical_hours": decision.time_to_critical_hours,
                "forecast_value_cm": decision.forecast_value_cm,
                "critical_level_cm": decision.critical_level_cm,
                "reason": decision.reason,
            },
            status_code=200,
        )

    @staticmethod
    def _retain_higher_level(decision, previous_level):
        if (
            previous_level is not None
            and PREPAREDNESS_LEVEL_RANK[previous_level]
            > PREPAREDNESS_LEVEL_RANK[decision.alert_level]
        ):
            return replace(
                decision,
                alert_level=previous_level,
                reason="previous_preparedness_level_retained_until_clear",
            )
        return decision

    def _start_or_update_process(
        self, case_id, refresh_id, decision, previous_level, previous_category
    ):
        process_key = self._store.process_instance_for(case_id)
        refresh_process = self._store.refresh_process_for(refresh_id)
        if process_key is None:
            process_key = self._start_process(
                case_id, refresh_id, decision, "opened"
            )
            self._store.record_process_instance(
                case_id,
                process_key,
                process_definition_id=self._process_definition_id,
                model_sha256=self._model_sha256(),
            )
            self._store.record_refresh_process(
                refresh_id,
                process_key,
                case_id,
                decision.location_id,
                process_mode="parent",
            )
            self._store.record_alert_level(case_id, decision.alert_level)
            self._publish_preparedness_decision(
                case_id, refresh_id, decision, "opened"
            )
        elif (
            refresh_process is not None
            and refresh_process.get("process_mode") == "parent"
        ):
            self._publish_preparedness_decision(
                case_id, refresh_id, decision, "opened"
            )
        elif (
            previous_level is None
            or decision.alert_level is not previous_level
            or decision.dmi_warning_category != previous_category
        ):
            self._publish_alert_level(case_id, refresh_id, decision)
            self._store.record_refresh_process(
                refresh_id,
                process_key,
                case_id,
                decision.location_id,
                process_mode="shared",
            )
            self._store.record_alert_level(case_id, decision.alert_level)
        else:
            self._store.record_refresh_process(
                refresh_id,
                process_key,
                case_id,
                decision.location_id,
                process_mode="shared",
            )

        if decision.dmi_warning_category != "NONE":
            self._store.record_dmi_warning_category(
                case_id, decision.dmi_warning_category
            )
        return process_key

    @staticmethod
    def _warning_transition(previous_case_id, previous_level, decision):
        if previous_case_id is None:
            return "opened"
        if (
            previous_level is None
            or PREPAREDNESS_LEVEL_RANK[decision.alert_level]
            > PREPAREDNESS_LEVEL_RANK[previous_level]
        ):
            return "escalated"
        return "continued"


def _refresh_case_id(refresh_id: str | None) -> str:
    return f"preparedness-refresh-{refresh_id or 'unknown'}"
