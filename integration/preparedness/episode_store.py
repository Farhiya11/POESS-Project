from dataclasses import asdict, dataclass, field, replace
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from .state import AlertLevel, DMI_WARNING_CATEGORIES


<<<<<<< HEAD
SCHEMA_VERSION = 8
=======
SCHEMA_VERSION = 6
>>>>>>> 3b72730 (Add event log service components and update project structure)
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class PreparednessEpisodeState:
    active_episodes: dict[str, str] = field(default_factory=dict)
    process_instances: dict[str, str] = field(default_factory=dict)
    alert_levels: dict[str, str] = field(default_factory=dict)
    dmi_warning_categories: dict[str, str] = field(default_factory=dict)
    processed_refreshes: dict[str, list[str]] = field(default_factory=dict)
<<<<<<< HEAD
    refresh_processes: dict[str, dict[str, str]] = field(default_factory=dict)
    refresh_outcomes: dict[str, str] = field(default_factory=dict)
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    process_models: dict[str, dict[str, str]] = field(default_factory=dict)
    pending_completions: dict[str, dict[str, str]] = field(default_factory=dict)


class PreparednessEpisodeStateFile:
    """Loads and atomically saves the persisted episode state."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._valid_levels = {level.value for level in AlertLevel}

    def load(self) -> PreparednessEpisodeState:
        if not self.path.exists():
            return PreparednessEpisodeState()
        try:
            with self.path.open(encoding="utf-8") as state_file:
                document = json.load(state_file)
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Unable to read alert episode state at {self.path}"
            ) from error

        if (
            not isinstance(document, dict)
            or document.get("version") not in range(1, SCHEMA_VERSION + 1)
            or not isinstance(document.get("active_episodes"), dict)
        ):
            raise RuntimeError(f"Invalid alert episode state at {self.path}")

        active = document["active_episodes"]
        active_case_ids = self._validate_active_episodes(active)
        process_instances = document.get("process_instances", {})
        self._validate_process_instances(process_instances, active_case_ids)
        alert_levels = document.get("alert_levels", {})
        self._validate_alert_levels(alert_levels, active_case_ids)
        categories = document.get("dmi_warning_categories", {})
        self._validate_categories(categories, active_case_ids)
        processed_refreshes = self._normalize_refreshes(
            document.get("processed_refreshes", {})
        )
<<<<<<< HEAD
        refresh_processes = self._normalize_refresh_processes(
            document.get("refresh_processes", {})
        )
        refresh_outcomes = self._normalize_refresh_outcomes(
            document.get("refresh_outcomes", {})
        )
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
        process_models = document.get("process_models", {})
        self._validate_process_models(process_models, process_instances)
        pending_completions = document.get("pending_completions", {})
        self._validate_pending_completions(pending_completions)

        return PreparednessEpisodeState(
            active_episodes=active,
            process_instances=process_instances,
            alert_levels=alert_levels,
            dmi_warning_categories=categories,
            processed_refreshes=processed_refreshes,
<<<<<<< HEAD
            refresh_processes=refresh_processes,
            refresh_outcomes=refresh_outcomes,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
            process_models=process_models,
            pending_completions=pending_completions,
        )

    def _validate_active_episodes(self, active: dict) -> set[str]:
        if not all(
            isinstance(location, str)
            and location
            and isinstance(case_id, str)
            and case_id
            for location, case_id in active.items()
        ):
            raise RuntimeError(f"Invalid active episode entry in {self.path}")
        return set(active.values())

    def _validate_process_instances(
        self, process_instances: object, active_case_ids: set[str]
    ) -> None:
        if not isinstance(process_instances, dict) or not all(
            isinstance(case_id, str)
            and case_id in active_case_ids
            and isinstance(instance_key, str)
            and instance_key
            for case_id, instance_key in process_instances.items()
        ):
            raise RuntimeError(f"Invalid process instance entry in {self.path}")

    def _validate_alert_levels(
        self, alert_levels: object, active_case_ids: set[str]
    ) -> None:
        if not isinstance(alert_levels, dict) or not all(
            isinstance(case_id, str)
            and case_id in active_case_ids
            and isinstance(level, str)
            and level in self._valid_levels
            for case_id, level in alert_levels.items()
        ):
            raise RuntimeError(f"Invalid alert level entry in {self.path}")

    def _validate_categories(
        self, categories: object, active_case_ids: set[str]
    ) -> None:
        if not isinstance(categories, dict) or not all(
            isinstance(case_id, str)
            and case_id in active_case_ids
            and isinstance(category, str)
            and category in DMI_WARNING_CATEGORIES
            for case_id, category in categories.items()
        ):
            raise RuntimeError(f"Invalid DMI warning category entry in {self.path}")

    def _normalize_refreshes(self, refreshes: object) -> dict[str, list[str]]:
        if not isinstance(refreshes, dict):
            raise RuntimeError(f"Invalid processed refresh entry in {self.path}")

        normalized: dict[str, list[str]] = {}
        for location, refresh_ids in refreshes.items():
            if not isinstance(location, str) or not location:
                raise RuntimeError(f"Invalid processed refresh entry in {self.path}")
            if isinstance(refresh_ids, str):
                refresh_ids = [refresh_ids]
            if not isinstance(refresh_ids, list) or not all(
                isinstance(refresh_id, str) and refresh_id
                for refresh_id in refresh_ids
            ):
                raise RuntimeError(f"Invalid processed refresh entry in {self.path}")
            normalized[location] = refresh_ids[-256:]
        return normalized

<<<<<<< HEAD
    def _normalize_refresh_processes(
        self, refresh_processes: object
    ) -> dict[str, dict[str, str]]:
        if not isinstance(refresh_processes, dict) or not all(
            isinstance(refresh_id, str)
            and refresh_id
            and isinstance(process, dict)
            and isinstance(process.get("process_instance_key"), str)
            and process["process_instance_key"]
            and isinstance(process.get("case_id"), str)
            and process["case_id"]
            and isinstance(process.get("location_id"), str)
            and process["location_id"]
            and isinstance(process.get("process_mode", "parent"), str)
            and process.get("process_mode", "parent") in {"parent", "shared"}
            and (
                process.get("simulation_id") is None
                or isinstance(process.get("simulation_id"), str)
                and process["simulation_id"].strip()
            )
            and (
                process.get("process_mode", "parent") != "shared"
                or isinstance(process.get("simulation_id"), str)
                and process["simulation_id"].strip()
            )
            for refresh_id, process in refresh_processes.items()
        ):
            raise RuntimeError(f"Invalid refresh process entry in {self.path}")
        normalized = {}
        for refresh_id, process in list(refresh_processes.items())[-256:]:
            normalized_process = {
                "process_instance_key": process["process_instance_key"],
                "case_id": process["case_id"],
                "location_id": process["location_id"],
                "process_mode": process.get("process_mode", "parent"),
            }
            if isinstance(process.get("simulation_id"), str):
                normalized_process["simulation_id"] = process["simulation_id"]
            normalized[refresh_id] = normalized_process
        return normalized

    def _normalize_refresh_outcomes(
        self, refresh_outcomes: object
    ) -> dict[str, str]:
        if not isinstance(refresh_outcomes, dict) or not all(
            isinstance(refresh_id, str)
            and refresh_id
            and isinstance(outcome, str)
            for refresh_id, outcome in refresh_outcomes.items()
        ):
            raise RuntimeError(f"Invalid refresh outcome entry in {self.path}")
        normalized = {}
        for refresh_id, outcome in list(refresh_outcomes.items())[-256:]:
            try:
                parsed = json.loads(outcome)
            except json.JSONDecodeError as error:
                raise RuntimeError(
                    f"Invalid refresh outcome entry in {self.path}"
                ) from error
            if not isinstance(parsed, dict):
                raise RuntimeError(f"Invalid refresh outcome entry in {self.path}")
            normalized[refresh_id] = outcome
        return normalized

=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    def _validate_process_models(
        self, process_models: object, process_instances: dict[str, str]
    ) -> None:
        if not isinstance(process_models, dict) or not all(
            isinstance(case_id, str)
            and case_id in process_instances
            and isinstance(metadata, dict)
            and all(
                key in {"process_definition_id", "model_sha256"}
                and isinstance(value, str)
                and value
                for key, value in metadata.items()
            )
            and (
                "model_sha256" not in metadata
                or SHA256_PATTERN.fullmatch(metadata["model_sha256"])
            )
            for case_id, metadata in process_models.items()
        ):
            raise RuntimeError(f"Invalid process model entry in {self.path}")

    def _validate_pending_completions(self, completions: object) -> None:
        if not isinstance(completions, dict) or not all(
            isinstance(case_id, str)
            and case_id
            and isinstance(completion, dict)
            and self._has_required_completion_fields(completion)
            for case_id, completion in completions.items()
        ):
            raise RuntimeError(f"Invalid pending completion entry in {self.path}")

    @staticmethod
    def _has_required_completion_fields(completion: dict) -> bool:
        required_fields = (
            "process_instance_key",
            "process_definition_id",
            "location_id",
            "refresh_id",
            "requested_at",
        )
        return (
            all(
                isinstance(completion.get(field), str) and completion[field]
                for field in required_fields
            )
            and isinstance(completion.get("model_sha256"), str)
            and SHA256_PATTERN.fullmatch(completion["model_sha256"]) is not None
        )

    def save(self, state: PreparednessEpisodeState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as state_file:
                temporary_path = Path(state_file.name)
                json.dump(
                    {"version": SCHEMA_VERSION, **asdict(state)},
                    state_file,
                    sort_keys=True,
                )
                state_file.flush()
                os.fsync(state_file.fileno())
            os.replace(temporary_path, self.path)
        except OSError as error:
            raise RuntimeError(
                f"Unable to persist alert episode state at {self.path}"
            ) from error
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()


_Value = TypeVar("_Value")


class PreparednessEpisodeStore:
    """Persists one stable case ID, process instance, and decision state per location."""

    _SHA256_PATTERN = SHA256_PATTERN

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(
            path
            if path is not None
            else os.getenv(
                "PREPAREDNESS_WARNING_STATE_FILE",
                "/data/preparedness_warning_episodes.json",
            )
        )
        self._lock = threading.Lock()
        self._state_file = PreparednessEpisodeStateFile(self.path)
        self._state = self._state_file.load()

    def case_id_for(self, location_id: str) -> str | None:
        location = location_id.strip()
        if not location:
            raise ValueError("location_id is required")
        with self._lock:
            return self._state.active_episodes.get(location)

    def alert_level_for(self, case_id: str) -> AlertLevel | None:
        with self._lock:
            level = self._state.alert_levels.get(case_id)
            return AlertLevel(level) if level is not None else None

    def dmi_warning_category_for(self, case_id: str) -> str | None:
        with self._lock:
            return self._state.dmi_warning_categories.get(case_id)

    def has_processed_refresh(self, location_id: str, refresh_id: str) -> bool:
        with self._lock:
            return refresh_id in self._state.processed_refreshes.get(
                location_id.strip(), []
            )

<<<<<<< HEAD
    def refresh_process_for(self, refresh_id: str) -> dict[str, str] | None:
        with self._lock:
            process = self._state.refresh_processes.get(refresh_id)
            return dict(process) if process is not None else None

    def simulation_process_for(
        self, simulation_id: str
    ) -> dict[str, str] | None:
        if not simulation_id or not simulation_id.strip():
            raise ValueError("simulation_id is required")
        with self._lock:
            for process in reversed(list(self._state.refresh_processes.values())):
                if (
                    process.get("simulation_id") == simulation_id
                    and process.get("process_mode") == "parent"
                ):
                    return dict(process)
        return None

    def record_refresh_process(
        self,
        refresh_id: str,
        process_instance_key: str,
        case_id: str,
        location_id: str,
        *,
        simulation_id: str | None = None,
        process_mode: str = "parent",
    ) -> None:
        if not refresh_id or not process_instance_key or not case_id or not location_id:
            raise ValueError(
                "refresh_id, process_instance_key, case_id, and location_id are required"
            )
        if process_mode not in {"parent", "shared"}:
            raise ValueError("process_mode must be 'parent' or 'shared'")
        if simulation_id is not None and not simulation_id.strip():
            raise ValueError("simulation_id cannot be blank")
        if process_mode == "shared" and simulation_id is None:
            raise ValueError("shared refreshes require a simulation_id")
        with self._lock:
            existing = self._state.refresh_processes.get(refresh_id)
            process = {
                "process_instance_key": process_instance_key,
                "case_id": case_id,
                "location_id": location_id,
                "process_mode": process_mode,
            }
            if simulation_id is not None:
                process["simulation_id"] = simulation_id
            if existing is not None:
                if existing != process:
                    raise ValueError(
                        "refresh_id already belongs to a different process"
                    )
                return
            refresh_processes = dict(self._state.refresh_processes)
            refresh_processes[refresh_id] = process
            refresh_processes = dict(list(refresh_processes.items())[-256:])
            self._commit(
                replace(self._state, refresh_processes=refresh_processes)
            )

    def record_refresh_outcome(
        self, refresh_id: str, outcome: dict[str, object]
    ) -> None:
        if not refresh_id or not isinstance(outcome, dict):
            raise ValueError("refresh_id and outcome are required")
        serialized = json.dumps(outcome, sort_keys=True, separators=(",", ":"))
        with self._lock:
            refresh_outcomes = dict(self._state.refresh_outcomes)
            refresh_outcomes[refresh_id] = serialized
            refresh_outcomes = dict(list(refresh_outcomes.items())[-256:])
            self._commit(
                replace(self._state, refresh_outcomes=refresh_outcomes)
            )

    def refresh_outcome_for(self, refresh_id: str) -> dict[str, object] | None:
        with self._lock:
            outcome = self._state.refresh_outcomes.get(refresh_id)
            return json.loads(outcome) if outcome is not None else None

=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    def record_processed_refresh(self, location_id: str, refresh_id: str) -> None:
        location = location_id.strip()
        if not location or not refresh_id:
            raise ValueError("location_id and refresh_id are required")
        with self._lock:
            updated_state = self._record_refresh(
                self._state, location, refresh_id
            )
            if updated_state is self._state:
                return
            self._commit(updated_state)

    @staticmethod
    def _record_refresh(
        state: PreparednessEpisodeState, location: str, refresh_id: str
    ) -> PreparednessEpisodeState:
        processed_refreshes = dict(state.processed_refreshes)
        location_refreshes = list(processed_refreshes.get(location, []))
        if refresh_id in location_refreshes:
            return state
        location_refreshes.append(refresh_id)
        processed_refreshes[location] = location_refreshes[-256:]
        return replace(state, processed_refreshes=processed_refreshes)

    @staticmethod
    def _without_case(
        mapping: dict[str, _Value], case_id: str | None
    ) -> dict[str, _Value]:
        updated = dict(mapping)
        if case_id is not None:
            updated.pop(case_id, None)
        return updated

    def _remove_episode(
        self, location: str
    ) -> tuple[str | None, PreparednessEpisodeState]:
        active_episodes = dict(self._state.active_episodes)
        case_id = active_episodes.pop(location, None)
        if case_id is None:
            return None, replace(self._state, active_episodes=active_episodes)
        updated_state = replace(
            self._state,
            active_episodes=active_episodes,
            process_instances=self._without_case(
                self._state.process_instances, case_id
            ),
            alert_levels=self._without_case(self._state.alert_levels, case_id),
            dmi_warning_categories=self._without_case(
                self._state.dmi_warning_categories, case_id
            ),
            process_models=self._without_case(self._state.process_models, case_id),
        )
        return case_id, updated_state

<<<<<<< HEAD
    def update_episode(
        self,
        location_id: str,
        qualifies: bool,
        *,
        new_case_id: str | None = None,
    ) -> str | None:
=======
    def update_episode(self, location_id: str, qualifies: bool) -> str | None:
>>>>>>> 3b72730 (Add event log service components and update project structure)
        """Reuse the active case ID, create an episode, or clear it on a clean refresh."""
        location = location_id.strip()
        if not location:
            raise ValueError("location_id is required")

        with self._lock:
            current_case_id = self._state.active_episodes.get(location)
            if qualifies and current_case_id:
                return current_case_id
            if not qualifies and current_case_id is None:
                return None

            if qualifies:
<<<<<<< HEAD
                case_id = new_case_id or f"preparedness-warning-{uuid4().hex}"
                if not case_id.strip():
                    raise ValueError("new_case_id cannot be blank")
=======
                case_id = f"preparedness-warning-{uuid4().hex}"
>>>>>>> 3b72730 (Add event log service components and update project structure)
                active_episodes = dict(self._state.active_episodes)
                active_episodes[location] = case_id
                updated_state = replace(
                    self._state, active_episodes=active_episodes
                )
            else:
                case_id, updated_state = self._remove_episode(location)

            self._commit(updated_state)
            return case_id

    def clear_episode_and_record_refresh(
        self, location_id: str, refresh_id: str
    ) -> None:
        location = location_id.strip()
        if not location or not refresh_id:
            raise ValueError("location_id and refresh_id are required")
        with self._lock:
            _, updated_state = self._remove_episode(location)
            updated_state = self._record_refresh(
                updated_state, location, refresh_id
            )
            self._commit(updated_state)

    def process_instance_for(self, case_id: str) -> str | None:
        with self._lock:
            return self._state.process_instances.get(case_id)

    def process_model_for(self, case_id: str) -> dict[str, str]:
        with self._lock:
            return dict(self._state.process_models.get(case_id, {}))

    def record_process_instance(
        self,
        case_id: str,
        process_instance_key: str,
        *,
        process_definition_id: str | None = None,
        model_sha256: str | None = None,
    ) -> None:
        if not process_instance_key:
            raise ValueError("process_instance_key is required")
        if process_definition_id is not None and not process_definition_id:
            raise ValueError("process_definition_id cannot be blank")
        if model_sha256 is not None and not self._SHA256_PATTERN.fullmatch(model_sha256):
            raise ValueError("model_sha256 must be a lowercase SHA-256 digest")
        with self._lock:
            if case_id not in self._state.active_episodes.values():
                raise ValueError("case_id is not an active alert episode")
            current_key = self._state.process_instances.get(case_id)
            if current_key is not None and current_key != process_instance_key:
                raise ValueError("case_id already has a different process instance")
            process_instances = dict(self._state.process_instances)
            process_instances[case_id] = process_instance_key
            process_models = dict(self._state.process_models)
            metadata = dict(process_models.get(case_id, {}))
            if process_definition_id is not None:
                metadata["process_definition_id"] = process_definition_id
            if model_sha256 is not None:
                metadata["model_sha256"] = model_sha256
            if metadata:
                process_models[case_id] = metadata
            if (
                current_key == process_instance_key
                and process_models == self._state.process_models
            ):
                return
            self._commit(
                replace(
                    self._state,
                    process_instances=process_instances,
                    process_models=process_models,
                )
            )

    def begin_trace_completion(
        self,
        case_id: str,
        process_instance_key: str,
        location_id: str,
        process_definition_id: str,
        model_sha256: str,
        refresh_id: str,
        requested_at: str,
    ) -> dict[str, str]:
        if not self._SHA256_PATTERN.fullmatch(model_sha256):
            raise ValueError("model_sha256 must be a lowercase SHA-256 digest")
        if not location_id.strip() or not process_definition_id or not refresh_id:
            raise ValueError(
                "location_id, process_definition_id, and refresh_id are required"
            )
        completion = {
            "process_instance_key": process_instance_key,
            "process_definition_id": process_definition_id,
            "model_sha256": model_sha256,
            "location_id": location_id.strip(),
            "refresh_id": refresh_id,
            "requested_at": requested_at,
        }
        with self._lock:
            pending = dict(self._state.pending_completions)
            existing = pending.get(case_id)
            active_case_id = self._state.active_episodes.get(location_id.strip())
            if active_case_id not in (None, case_id):
                raise ValueError("location_id belongs to a different active episode")
            if existing is not None:
                if any(
                    existing[field] != completion[field]
                    for field in (
                        "process_instance_key",
                        "process_definition_id",
                        "model_sha256",
                        "location_id",
                        "refresh_id",
                    )
                ):
                    raise ValueError("case_id already has a different pending completion")
                completion = existing
            elif (
                self._state.process_instances.get(case_id) != process_instance_key
                or active_case_id != case_id
            ):
                raise ValueError("process instance does not match the active episode")
            else:
                pending[case_id] = completion

            _, updated_state = self._remove_episode(location_id.strip())
            updated_state = self._record_refresh(
                updated_state, location_id.strip(), refresh_id
            )
            self._commit(
                replace(
                    updated_state,
                    pending_completions=pending,
                )
            )
            return {"case_id": case_id, **completion}

<<<<<<< HEAD
    def begin_refresh_trace_completion(
        self,
        case_id: str,
        process_instance_key: str,
        location_id: str,
        process_definition_id: str,
        model_sha256: str,
        refresh_id: str,
        requested_at: str,
    ) -> dict[str, str]:
        if not case_id.strip() or not location_id.strip() or not process_definition_id:
            raise ValueError(
                "case_id, location_id, and process_definition_id are required"
            )
        if not self._SHA256_PATTERN.fullmatch(model_sha256):
            raise ValueError("model_sha256 must be a lowercase SHA-256 digest")
        completion = {
            "process_instance_key": process_instance_key,
            "process_definition_id": process_definition_id,
            "model_sha256": model_sha256,
            "location_id": location_id.strip(),
            "refresh_id": refresh_id,
            "requested_at": requested_at,
        }
        if not all(completion.values()):
            raise ValueError("refresh completion fields are required")
        with self._lock:
            pending = dict(self._state.pending_completions)
            existing = pending.get(case_id)
            if existing is not None:
                if any(
                    existing[field] != completion[field]
                    for field in completion
                ):
                    raise ValueError(
                        "case_id already has a different pending completion"
                    )
                completion = existing
            else:
                pending[case_id] = completion
                self._commit(
                    replace(self._state, pending_completions=pending)
                )
            return {"case_id": case_id, **completion}

=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    def pending_completion_records(self) -> list[dict[str, str]]:
        with self._lock:
            return [
                {"case_id": case_id, **completion}
                for case_id, completion in self._state.pending_completions.items()
            ]

    def complete_pending_completion(
        self, case_id: str, process_instance_key: str
    ) -> None:
        with self._lock:
            existing = self._state.pending_completions.get(case_id)
            if existing is None:
                return
            if existing["process_instance_key"] != process_instance_key:
                raise ValueError("process instance does not match pending completion")
            pending = dict(self._state.pending_completions)
            del pending[case_id]
            self._commit(replace(self._state, pending_completions=pending))

    def record_alert_level(self, case_id: str, level: AlertLevel) -> None:
        with self._lock:
            if case_id not in self._state.active_episodes.values():
                raise ValueError("case_id is not an active alert episode")
            alert_levels = dict(self._state.alert_levels)
            alert_levels[case_id] = level.value
            self._commit(replace(self._state, alert_levels=alert_levels))

    def record_dmi_warning_category(self, case_id: str, category: str) -> None:
        if category not in DMI_WARNING_CATEGORIES or category == "NONE":
            raise ValueError("an active episode requires a DMI warning category")
        with self._lock:
            if case_id not in self._state.active_episodes.values():
                raise ValueError("case_id is not an active alert episode")
            dmi_warning_categories = dict(self._state.dmi_warning_categories)
            dmi_warning_categories[case_id] = category
            self._commit(
                replace(self._state, dmi_warning_categories=dmi_warning_categories)
            )

    def _commit(self, state: PreparednessEpisodeState) -> None:
        self._state_file.save(state)
        self._state = state