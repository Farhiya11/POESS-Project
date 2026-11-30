import json
from typing import Any, Callable

from flask import jsonify, request


class PreparednessForecastRoute:
    """Starts and reports parent process instances for DMI forecast refreshes."""

    def __init__(
        self,
        *,
        logger: Any,
        start_refresh: Callable[..., dict[str, str]],
        get_refresh_status: Callable[[str], dict[str, Any] | None],
    ) -> None:
        self._logger = logger
        self._start_refresh = start_refresh
        self._get_refresh_status = get_refresh_status

    def register(self, app) -> None:
        app.add_url_rule(
            "/preparedness/forecast_refreshes",
            "preparedness_forecast_refresh",
            self.start,
            methods=["POST"],
        )
        app.add_url_rule(
            "/preparedness/refreshes/<refresh_id>",
            "preparedness_refresh_status",
            self.status,
            methods=["GET"],
        )

    def start(self):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "JSON data is required"}), 400

        refresh_id = data.get("refresh_id")
        location_id = data.get("location_id")
        forecasts_json = data.get("forecasts_json")
        policy_json = data.get("policy_json")
        simulation_id = data.get("simulation_id")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (refresh_id, location_id, forecasts_json, policy_json)
        ):
            return jsonify(
                {"error": "refresh_id, location_id, forecasts_json, and policy_json are required"}
            ), 400
        if simulation_id is not None and (
            not isinstance(simulation_id, str)
            or not simulation_id.strip()
            or len(simulation_id) > 128
        ):
            return jsonify(
                {"error": "simulation_id must be a non-empty string of at most 128 characters"}
            ), 400

        try:
            forecasts = json.loads(forecasts_json)
            policy = json.loads(policy_json)
        except json.JSONDecodeError:
            return jsonify(
                {"error": "forecasts_json and policy_json must contain valid JSON"}
            ), 400
        if not isinstance(forecasts, list) or not isinstance(policy, dict):
            return jsonify(
                {"error": "forecasts_json must be an array and policy_json an object"}
            ), 400

        try:
            arguments = (
                refresh_id.strip(),
                location_id.strip(),
                forecasts_json,
                policy_json,
            )
            if simulation_id is None:
                result = self._start_refresh(*arguments)
            else:
                result = self._start_refresh(
                    *arguments, simulation_id=simulation_id.strip()
                )
        except ValueError as error:
            self._logger.warning(
                "Rejected DMI forecast process request for refresh %s: %s",
                refresh_id,
                error,
            )
            return jsonify({"error": str(error)}), 409
        except RuntimeError:
            self._logger.exception(
                "Unable to start DMI forecast process for refresh %s", refresh_id
            )
            return jsonify({"error": "DMI forecast process could not be started"}), 503
        if result.get("submission_status") == "failed":
            return jsonify({"status": "failed", **result}), 503
        return jsonify({"status": "accepted", **result}), 202

    def status(self, refresh_id: str):
        result = self._get_refresh_status(refresh_id)
        if result is None:
            return jsonify({"error": "refresh was not found"}), 404
        return jsonify(result)
