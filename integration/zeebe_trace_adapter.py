from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote

import requests


class ZeebeTraceAdapter:
    """Reads Zeebe process status and seals its BPMN trace in the event logger."""

    def __init__(
        self,
        *,
        process_instance_url: str,
        event_logger_url: str,
        request_timeout: int | Callable[[], int],
    ) -> None:
        self._process_instance_url = process_instance_url
        self._event_logger_url = event_logger_url
        self._request_timeout = (
            request_timeout
            if callable(request_timeout)
            else lambda: request_timeout
        )

    def read_status(
        self, completion: dict[str, str]
    ) -> tuple[str | None, str | None, str]:
        process_key = completion["process_instance_key"]
        process_url = (
            f"{self._process_instance_url.rstrip('/')}/"
            f"{quote(process_key, safe='')}"
        )
        try:
            response = requests.get(process_url, timeout=5)
            if response.status_code == 404:
                return None, None, "process instance is not visible yet"
            response.raise_for_status()
            instance = response.json()
            if not isinstance(instance, dict):
                return None, None, "process-instance response must be an object"
        except (requests.RequestException, ValueError) as error:
            return None, None, str(error)

        state = str(
            instance.get("state")
            or instance.get("status")
            or instance.get("processInstanceState")
            or ""
        ).upper()
        completed_at = self._completion_timestamp(instance)
        observation = f"process instance state is {state or 'unknown'}"
        return state or None, completed_at, observation

    def seal(
        self, completion: dict[str, str], process_state: str, completed_at: str
    ) -> None:
        case_id = completion["case_id"]
        try:
            response = requests.post(
                (
                    f"{self._event_logger_url.rstrip('/')}/traces/bpmn/"
                    f"{quote(case_id, safe='')}/seal"
                ),
                json={
                    "process_instance_key": completion["process_instance_key"],
                    "process_definition_id": completion["process_definition_id"],
                    "model_sha256": completion["model_sha256"],
                    "process_state": process_state,
                    "completed_at": completed_at,
                },
                timeout=self._request_timeout(),
            )
            response.raise_for_status()
        except requests.RequestException as error:
            raise RuntimeError(
                f"Unable to seal BPMN trace for case {case_id}"
            ) from error

    @staticmethod
    def _completion_timestamp(instance: dict[str, Any]) -> str | None:
        value = instance.get("endDate") or instance.get("endTime")
        if not isinstance(value, str):
            return None
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return timestamp.isoformat()
