import hashlib
import threading
from typing import Any, Callable

from .decision_route import PreparednessDecisionRoute
from .decisions import PreparednessDecisionHandler, PreparednessDecisionResult
from .episode_store import PreparednessEpisodeStore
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
        event_logger_url: Callable[[], str],
        timeout: Callable[[], int],
        now: Callable[[], str],
        get_client: Callable[[], Any],
        get_worker: Callable[[], Any],
        run_async: Callable[[Any], Any],
        publish_message: Callable[..., Any],
        deployed_model_sha256: Callable[[], str | None],
        schedule_completion: Callable[[dict[str, str]], None],
        episode_store: PreparednessEpisodeStore | None = None,
        get_episode_store: Callable[[], PreparednessEpisodeStore] | None = None,
        emit_event_callback: Callable[..., None] | None = None,
        model_fingerprint: Callable[[], str] | None = None,
        start_process_callback: Callable[..., str] | None = None,
        publish_alert_level_callback: Callable[..., None] | None = None,
    ) -> None:
        self._bpmn_file = bpmn_file
        self._process_id = process_id
        if get_episode_store is None:
            self._episode_store = episode_store or PreparednessEpisodeStore()
            self._get_episode_store = lambda: self._episode_store
        else:
            self._episode_store = episode_store
            self._get_episode_store = get_episode_store
        self._emit_event_callback = emit_event_callback or self.emit_event
        self._model_fingerprint = model_fingerprint or self.model_sha256
        self._start_process_callback = (
            start_process_callback or self.start_warning_process
        )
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
            emit_event=lambda *args, **kwargs: self.emit_event(*args, **kwargs)
        )
        self.process_service = PreparednessProcessService(
            get_client=get_client,
            get_worker=get_worker,
            get_store=self._get_episode_store,
            run_async=run_async,
            publish_message=publish_message,
            process_id=process_id,
            deployed_model_sha256=deployed_model_sha256,
            model_sha256=lambda: self._model_fingerprint(),
            start_lock=self._lock,
            logger=app.logger,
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
            start_process=lambda **kwargs: self._start_process_callback(
                **kwargs
            ),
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
        )
        self.decision_route.register(app)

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

    def start_warning_process(
        self, case_id: str, refresh_id: str, decision: PreparednessWarningDecision
    ) -> str:
        return self.process_service.start_warning_process(
            case_id, refresh_id, decision
        )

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
        return self.decision_handler.handle(decision, refresh_id, raw_payload)
