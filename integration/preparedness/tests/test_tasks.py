import asyncio

from integration.preparedness.tasks import PreparednessTaskHandlers


def test_police_worker_types_are_registered() -> None:
    registrations = {}

    class Worker:
        def task(self, *, task_type, variables_to_fetch):
            def register(handler):
                registrations[task_type] = (variables_to_fetch, handler)
                return handler

            return register

    handlers = PreparednessTaskHandlers(lambda *args, **kwargs: None)
    handlers.register(Worker())

    assert {
        "notify-police",
        "mobilize-police",
        "evacuate-citizens",
    }.issubset(registrations)
    assert registrations["notify-police"][0] == [
        "caseId",
        "alertLevel",
        "refreshId",
        "locationId",
    ]


def test_operational_preparedness_does_not_run_police_callbacks() -> None:
    events = []
    handlers = PreparednessTaskHandlers(
        lambda *args, **kwargs: events.append((args, kwargs))
    )

    result = asyncio.run(
        handlers.send_preparedness_notice(
            "case-1",
            "OPERATIONAL",
            "refresh-1",
            "copenhagen",
        )
    )

    assert result == {"operationalPreparednessCompleted": True}
    assert [event[0][0] for event in events] == ["Operational preparedness"]
    assert events[0][1]["role"] == "camunda"


def test_police_workers_emit_only_correlated_police_action_events() -> None:
    events = []
    handlers = PreparednessTaskHandlers(
        lambda *args, **kwargs: events.append((args, kwargs))
    )

    for handler in (
        handlers.notify_police,
        handlers.mobilize_police,
        handlers.evacuate_citizens,
    ):
        asyncio.run(handler("case-1", "OPERATIONAL", "refresh-1", "copenhagen"))

    assert [event[0][0] for event in events] == [
        "Police notified",
        "Police mobilized",
        "Citizen evacuation",
    ]
    assert all(
        event[0][1:4] == ("case-1", "refresh-1", "copenhagen")
        for event in events
    )
    assert all(event[1]["role"] == "police" for event in events)
    assert all(
        event[1]["durable"] and event[1]["required"] for event in events
    )


def test_non_operational_preparedness_only_emits_its_own_event() -> None:
    events = []
    handlers = PreparednessTaskHandlers(
        lambda *args, **kwargs: events.append((args, kwargs))
    )

    asyncio.run(
        handlers.send_preparedness_notice(
            "case-1",
            "STATE",
            "refresh-1",
            "copenhagen",
        )
    )

    assert [event[0][0] for event in events] == ["Operational preparedness"]
