import asyncio

from integration.preparedness.tasks import PreparednessTaskHandlers


def test_operational_preparedness_emits_correlated_police_trace_events() -> None:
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
    police_events = events[1:]
    assert [event[0][0] for event in police_events] == [
        "Police notified",
        "Police mobilized",
        "Citizen evacuation",
    ]
    assert all(
        event[0][1:4] == ("case-1", "refresh-1", "copenhagen")
        for event in police_events
    )
    assert all(event[1]["role"] == "police" for event in police_events)
    assert all(
        event[1]["durable"] and event[1]["required"] for event in police_events
    )


def test_non_operational_preparedness_does_not_run_police_callback() -> None:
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
