from typing import Any, Callable

from flask import jsonify


class PreparednessForecastRoute:
    """Reports the decision and process status for a Siddhi forecast refresh."""

    def __init__(
        self,
        *,
        get_refresh_status: Callable[[str], dict[str, Any] | None],
    ) -> None:
        self._get_refresh_status = get_refresh_status

    def register(self, app) -> None:
        app.add_url_rule(
            "/preparedness/refreshes/<refresh_id>",
            "preparedness_refresh_status",
            self.status,
            methods=["GET"],
        )

    def status(self, refresh_id: str):
        result = self._get_refresh_status(refresh_id)
        if result is None:
            return jsonify({"error": "refresh was not found"}), 404
        return jsonify(result)
