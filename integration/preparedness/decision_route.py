import json
from typing import Any, Callable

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
    ) -> None:
        self._logger = logger
        self._emit_event = emit_event
        self._case_id_for_refresh = case_id_for_refresh
        self._handle_decision = handle_decision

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
            self._logger.error(
                "Siddhi rejected preparedness refresh %s: %s",
                payload.get("refresh_id"),
                payload.get("reason"),
            )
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
            return jsonify({"error": "unsupported Siddhi decision status"}), 400

        try:
            decision = parse_preparedness_decision(payload)
        except ValueError as error:
            return self._reject_decision(payload, str(error))

        refresh_id = payload["refresh_id"].strip()
        result = self._handle_decision(
            decision,
            refresh_id,
            raw_payload=payload,
        )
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
        self._emit_event(
            event,
            self._case_id_for_refresh(
                payload.get("location_id"), payload.get("refresh_id")
            ),
            payload.get("refresh_id"),
            payload.get("location_id"),
            event_payload,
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
        return jsonify({"error": reason}), 400
