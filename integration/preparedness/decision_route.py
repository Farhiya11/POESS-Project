import json
from typing import Any, Callable

<<<<<<< HEAD
import grpc
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
from flask import jsonify, request

from .decisions import PreparednessDecisionResult, parse_preparedness_decision


class PreparednessDecisionRoute:
    """Validates decision requests and delegates accepted decisions."""

    def __init__(
        self,
        *,
        logger: Any,
        emit_event: Callable[..., None],
        case_id_for_refresh: Callable[[Any, Any], str],
        handle_decision: Callable[..., PreparednessDecisionResult],
<<<<<<< HEAD
        publish_outcome: Callable[[str, str, dict[str, Any]], None],
        trace_case_id_for_refresh: Callable[[Any, Any], str] | None = None,
        event_context_for_refresh: Callable[[Any], dict[str, str]] | None = None,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    ) -> None:
        self._logger = logger
        self._emit_event = emit_event
        self._case_id_for_refresh = case_id_for_refresh
<<<<<<< HEAD
        self._trace_case_id_for_refresh = (
            trace_case_id_for_refresh or case_id_for_refresh
        )
        self._event_context_for_refresh = event_context_for_refresh or (
            lambda refresh_id: {"origin": "dmi", "process_mode": "parent"}
        )
        self._handle_decision = handle_decision
        self._publish_outcome = publish_outcome
=======
        self._handle_decision = handle_decision
>>>>>>> 3b72730 (Add event log service components and update project structure)

    def register(self, app) -> None:
        app.add_url_rule(
            "/preparedness_decision",
            "preparedness_decision",
            self.handle,
            methods=["POST"],
        )

    def handle(self):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "JSON data is required"}), 400

        event = data.get("event", data)
        if not isinstance(event, dict):
            return jsonify({"error": "event must be a JSON object"}), 400

        decision_json = event.get("decision_json")
        if not isinstance(decision_json, str):
            return jsonify({"error": "decision_json is required"}), 400
        try:
            payload = json.loads(decision_json)
        except json.JSONDecodeError:
            self._logger.error("Siddhi sent malformed decision JSON")
            return jsonify({"error": "decision_json must contain valid JSON"}), 400
        if not isinstance(payload, dict):
            return jsonify({"error": "decision_json must contain an object"}), 400

        status = payload.get("status")
        if status == "disabled":
            self._emit_refresh_event(
                "PreparednessRefreshDisabled",
                payload,
                {"event_type": "disabled", "decision": payload},
            )
<<<<<<< HEAD
            trace_persisted = self._emit_evaluation_status(
                payload,
                lifecycle="skipped",
                status="disabled",
                reason=str(payload.get("reason") or "policy_disabled"),
            )
            try:
                self._publish_outcome(
                    payload.get("refresh_id"),
                    "disabled",
                    {
                        "body": {
                            "status": "disabled",
                            "location_id": payload.get("location_id"),
                            "reason": payload.get("reason") or "policy_disabled",
                        }
                    },
                )
            except (grpc.RpcError, RuntimeError, TimeoutError):
                self._logger.exception(
                    "Unable to deliver disabled decision for refresh %s",
                    payload.get("refresh_id"),
                )
                return jsonify({"error": "Preparedness refresh could not be completed"}), 503
            if not trace_persisted:
                return jsonify(
                    {"error": "Forecast evaluation trace could not be persisted"}
                ), 503
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
            return jsonify(
                {"status": "disabled", "refresh_id": payload.get("refresh_id")}
            ), 200
        if status in ("configuration_error", "input_error"):
            self._emit_refresh_event(
                "PreparednessRefreshRejected",
                payload,
                {"event_type": status, "decision": payload},
                error=str(payload.get("reason") or status),
            )
<<<<<<< HEAD
            trace_persisted = self._emit_evaluation_status(
                payload,
                lifecycle="failed",
                status=status,
                reason=str(payload.get("reason") or status),
            )
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
            self._logger.error(
                "Siddhi rejected preparedness refresh %s: %s",
                payload.get("refresh_id"),
                payload.get("reason"),
            )
<<<<<<< HEAD
            try:
                self._publish_outcome(
                    payload.get("refresh_id"),
                    "error",
                    {
                        "body": {
                            "status": status,
                            "location_id": payload.get("location_id"),
                            "reason": payload.get("reason") or status,
                        }
                    },
                )
            except (grpc.RpcError, RuntimeError, TimeoutError):
                self._logger.exception(
                    "Unable to deliver rejected decision for refresh %s",
                    payload.get("refresh_id"),
                )
                return jsonify(
                    {"error": "Preparedness refresh could not be completed"}
                ), 503
            if not trace_persisted:
                return jsonify(
                    {"error": "Forecast evaluation trace could not be persisted"}
                ), 503
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
            return jsonify(
                {
                    "error": "Siddhi could not evaluate the preparedness refresh",
                    "reason": payload.get("reason"),
                }
            ), 503 if status == "configuration_error" else 400
        if status != "decision":
            self._emit_refresh_event(
                "PreparednessRefreshRejected",
                payload,
                {"event_type": "unsupported_status", "decision": payload},
                error="unsupported Siddhi decision status",
            )
<<<<<<< HEAD
            trace_persisted = self._emit_evaluation_status(
                payload,
                lifecycle="failed",
                status="unsupported_status",
                reason="unsupported Siddhi decision status",
            )
            refresh_id = payload.get("refresh_id")
            if isinstance(refresh_id, str) and refresh_id.strip():
                try:
                    self._publish_outcome(
                        refresh_id.strip(),
                        "error",
                        {
                            "body": {
                                "status": "rejected",
                                "location_id": payload.get("location_id"),
                                "reason": "unsupported Siddhi decision status",
                            }
                        },
                    )
                except (grpc.RpcError, RuntimeError, TimeoutError):
                    self._logger.exception(
                        "Unable to deliver unsupported decision outcome for refresh %s",
                        refresh_id,
                    )
                    return jsonify(
                        {"error": "Preparedness refresh could not be completed"}
                    ), 503
            if not trace_persisted:
                return jsonify(
                    {"error": "Forecast evaluation trace could not be persisted"}
                ), 503
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
            return jsonify({"error": "unsupported Siddhi decision status"}), 400

        try:
            decision = parse_preparedness_decision(payload)
        except ValueError as error:
            return self._reject_decision(payload, str(error))

        refresh_id = payload["refresh_id"].strip()
<<<<<<< HEAD
        try:
            result = self._handle_decision(
                decision,
                refresh_id,
                raw_payload=payload,
            )
        except (grpc.RpcError, RuntimeError, TimeoutError):
            self._logger.exception(
                "Unable to deliver preparedness decision for refresh %s",
                refresh_id,
            )
            return jsonify(
                {"error": "Preparedness decision could not be delivered"}
            ), 503
=======
        result = self._handle_decision(
            decision,
            refresh_id,
            raw_payload=payload,
        )
>>>>>>> 3b72730 (Add event log service components and update project structure)
        self._logger.info(
            "DMI forecast outcome refresh=%s location=%s alert_level=%s "
            "status=%s warning_category=%s forecast_cm=%s lead_hours=%s "
            "reason=%s",
            refresh_id,
            decision.location_id,
            decision.alert_level.value,
            result.body.get("status", "error"),
            decision.dmi_warning_category,
            decision.forecast_value_cm,
            decision.time_to_critical_hours,
            decision.reason,
        )
        return jsonify(result.body), result.status_code

    def _emit_refresh_event(
        self, event, payload, event_payload, *, error=""
    ) -> None:
<<<<<<< HEAD
        event_context = self._event_context_for_refresh(payload.get("refresh_id"))
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        self._emit_event(
            event,
            self._case_id_for_refresh(
                payload.get("location_id"), payload.get("refresh_id")
            ),
            payload.get("refresh_id"),
            payload.get("location_id"),
<<<<<<< HEAD
            {**event_payload, **event_context},
=======
            event_payload,
>>>>>>> 3b72730 (Add event log service components and update project structure)
            error=error,
        )

    def _reject_decision(self, payload, reason):
        self._emit_refresh_event(
            "PreparednessRefreshRejected",
            payload,
            {
                "event_type": "communication_validation_error",
                "decision": payload,
            },
            error=reason,
        )
<<<<<<< HEAD
        trace_persisted = self._emit_evaluation_status(
            payload,
            lifecycle="failed",
            status="invalid_decision",
            reason=reason,
        )
        refresh_id = payload.get("refresh_id")
        if isinstance(refresh_id, str) and refresh_id.strip():
            try:
                self._publish_outcome(
                    refresh_id.strip(),
                    "error",
                    {
                        "body": {
                            "status": "rejected",
                            "location_id": payload.get("location_id"),
                            "reason": reason,
                        }
                    },
                )
            except (grpc.RpcError, RuntimeError, TimeoutError):
                self._logger.exception(
                    "Unable to deliver rejected decision for refresh %s",
                    refresh_id,
                )
                return jsonify(
                    {"error": "Preparedness refresh could not be completed"}
                ), 503
        if not trace_persisted:
            return jsonify(
                {"error": "Forecast evaluation trace could not be persisted"}
            ), 503
        return jsonify({"error": reason}), 400

    def _emit_evaluation_status(
        self, payload, *, lifecycle, status, reason=""
    ) -> bool:
        try:
            event_context = self._event_context_for_refresh(
                payload.get("refresh_id")
            )
            self._emit_event(
                "Process and evaluate DMI forecast",
                self._trace_case_id_for_refresh(
                    payload.get("location_id"), payload.get("refresh_id")
                ),
                payload.get("refresh_id"),
                payload.get("location_id"),
                {
                    "event_type": "forecast_evaluation",
                    "lifecycle": lifecycle,
                    "status": status,
                    "reason": reason,
                    **event_context,
                },
                role="KDI",
                error=reason if lifecycle == "failed" else "",
                durable=True,
                required=True,
            )
        except RuntimeError:
            self._logger.exception(
                "Unable to persist forecast evaluation trace for refresh %s",
                payload.get("refresh_id"),
            )
            return False
        return True
=======
        return jsonify({"error": reason}), 400
>>>>>>> 3b72730 (Add event log service components and update project structure)
