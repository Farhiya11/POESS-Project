from threading import Lock, Thread
import time
from typing import Any, Callable


class TraceMonitor:
    """Polls execution status, seals completed traces, and clears pending records."""

    def __init__(
        self,
        *,
        get_pending: Callable[[], list[dict[str, str]]],
        complete: Callable[[dict[str, str]], None],
        read_status: Callable[[dict[str, str]], tuple[str | None, str | None, str]],
        seal_trace: Callable[[dict[str, str], str, str], None],
        monitor_id: Callable[[dict[str, str]], str],
        logger: Any,
        terminal_states: set[str],
        poll_interval: int | Callable[[], int],
        poll_attempts: int | Callable[[], int],
        now: Callable[[], str],
    ) -> None:
        self._get_pending = get_pending
        self._complete = complete
        self._read_status = read_status
        self._seal_trace = seal_trace
        self._monitor_id = monitor_id
        self._logger = logger
        self._terminal_states = {state.upper() for state in terminal_states}
        self._poll_interval = self._config_value(poll_interval)
        self._poll_attempts = self._config_value(poll_attempts)
        self._now = now
        self._watchers: set[str] = set()
        self._lock = Lock()

    @staticmethod
    def _config_value(value: int | Callable[[], int]) -> Callable[[], int]:
        return value if callable(value) else lambda: value

    def watch(self, completion: dict[str, str]) -> None:
        case_id = completion["case_id"]
        monitor_id = self._monitor_id(completion)
        last_observation = "no execution status was returned"
        try:
            state, completed_at, last_observation = self._wait_for_terminal_state(
                completion
            )
            if state is None:
                self._logger.error(
                    "Did not observe terminal state for case %s, execution %s after "
                    "%s polls; last observation: %s. Trace remains unsealed.",
                    case_id,
                    monitor_id,
                    self._poll_attempts(),
                    last_observation,
                )
                return

            self._seal_trace(completion, state, completed_at)
            self._complete(completion)
            print(
                f"[Conformance] Sealed trace for case {case_id} "
                f"(execution {monitor_id}, state {state})",
                flush=True,
            )
        except (RuntimeError, TypeError, ValueError, OSError, KeyError):
            self._logger.exception(
                "Unable to seal completed trace for case %s, execution %s; "
                "pending trace record is retained for retry.",
                case_id,
                monitor_id,
            )
        finally:
            with self._lock:
                self._watchers.discard(monitor_id)

    def _wait_for_terminal_state(
        self, completion: dict[str, str]
    ) -> tuple[str | None, str | None, str]:
        last_observation = "no execution status was returned"
        for _ in range(self._poll_attempts()):
            state, completed_at, last_observation = self._read_status(completion)
            normalized_state = str(state or "").upper()
            if normalized_state in self._terminal_states:
                return normalized_state, completed_at or self._now(), ""
            time.sleep(self._poll_interval())
        return None, None, last_observation

    def schedule(self, completion: dict[str, str]) -> None:
        monitor_id = self._monitor_id(completion)
        with self._lock:
            if monitor_id in self._watchers:
                return
            self._watchers.add(monitor_id)
        Thread(
            target=self.watch,
            args=(completion,),
            name=f"trace-monitor-{monitor_id}",
            daemon=True,
        ).start()

    def resume_pending(self) -> None:
        for completion in self._get_pending():
            self.schedule(completion)
