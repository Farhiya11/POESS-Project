from typing import Callable

from pyzeebe import ZeebeWorker

from .state import AlertLevel


class PreparednessTaskHandlers:
    """Implements the preparedness BPMN workers and their trace logging."""

    def __init__(
        self,
        emit_event: Callable[..., None],
    ) -> None:
        self._emit_event = emit_event

    def register(self, worker: ZeebeWorker) -> None:
        tasks = (
            ("evaluate-forecast", ["alertLevel"], self.evaluate_forecast),
            (
                "prepare-internal",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.internal_preparedness,
            ),
            (
                "prepare-information",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.information_preparedness,
            ),
            (
                "prepare-staff",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.staff_preparedness,
            ),
            (
                "send-preparedness-notice",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.send_preparedness_notice,
            ),
            (
                "notify-police",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.notify_police,
            ),
            (
                "mobilize-police",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.mobilize_police,
            ),
            (
                "evacuate-citizens",
                ["caseId", "alertLevel", "refreshId", "locationId"],
                self.evacuate_citizens,
            ),
        )
        for task_type, variables, handler in tasks:
            worker.task(
                task_type=task_type,
                variables_to_fetch=variables,
            )(handler)

    @staticmethod
    async def evaluate_forecast(alertLevel):
        try:
            parsed_level = AlertLevel(alertLevel)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"Unknown preparedness alert level: {alertLevel!r}"
            ) from error
        return {"isCritical": parsed_level is not AlertLevel.NONE}

    async def perform(
        self,
        task_name,
        activity_name,
        caseId,
        alertLevel,
        refreshId=None,
        locationId=None,
        role="camunda",
    ):
        try:
            print(
                f"[Camunda] Simulating {task_name} for case {caseId} "
                f"(refresh {refreshId or 'unknown'}) at alert level {alertLevel}",
                flush=True,
            )
            result = {f"{task_name}Completed": True}
        except Exception as error:
            self._emit_event(
                activity_name,
                caseId,
                refreshId,
                locationId,
                {
                    "event_type": "preparedness_task_failed",
                    "lifecycle": "failed",
                    "task_type": task_name,
                    "alert_level": alertLevel,
                },
                role=role,
                error=str(error),
                durable=True,
            )
            raise

        self._emit_event(
            activity_name,
            caseId,
            refreshId,
            locationId,
            {
                "event_type": "preparedness_task_completed",
                "lifecycle": "complete",
                "task_type": task_name,
                "alert_level": alertLevel,
            },
            role=role,
            durable=True,
            required=True,
        )
        return result

    async def internal_preparedness(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "internalPreparedness",
            "Internal preparedness",
            caseId,
            alertLevel,
            refreshId,
            locationId,
        )

    async def information_preparedness(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "informationPreparedness",
            "Information preparedness",
            caseId,
            alertLevel,
            refreshId,
            locationId,
        )

    async def staff_preparedness(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "staffPreparedness",
            "Staff preparedness",
            caseId,
            alertLevel,
            refreshId,
            locationId,
        )

    async def send_preparedness_notice(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "operationalPreparedness",
            "Operational preparedness",
            caseId,
            alertLevel,
            refreshId,
            locationId,
        )

    async def notify_police(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "policeNotification",
            "Police notified",
            caseId,
            alertLevel,
            refreshId,
            locationId,
            role="police",
        )

    async def mobilize_police(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "policeMobilization",
            "Police mobilized",
            caseId,
            alertLevel,
            refreshId,
            locationId,
            role="police",
        )

    async def evacuate_citizens(
        self, caseId, alertLevel, refreshId=None, locationId=None
    ):
        return await self.perform(
            "citizenEvacuation",
            "Citizen evacuation",
            caseId,
            alertLevel,
            refreshId,
            locationId,
            role="police",
        )
