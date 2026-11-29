import xml.etree.ElementTree as ET
from pathlib import Path


BPMN_PATH = (
    Path(__file__).parents[3]
    / "pais"
    / "bpmn"
    / "microservice"
    / "Disaster_Attention_Protocol_camunda.bpmn"
)
BPMN_NAMESPACE = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
ZEEBE_NAMESPACE = "{http://camunda.org/schema/zeebe/1.0}"


def test_alert_updates_are_correlated_and_worker_types_are_registered() -> None:
    root = ET.parse(BPMN_PATH).getroot()
    message = root.find(f"{BPMN_NAMESPACE}message[@name='AlertLevelUpdated']")
    assert message is not None
    subscription = message.find(
        f"{BPMN_NAMESPACE}extensionElements/{ZEEBE_NAMESPACE}subscription"
    )
    assert subscription is not None
    assert subscription.attrib["correlationKey"] == "=caseId"

    task_types = {
        task_definition.attrib.get("type")
        for task_definition in root.findall(f".//{ZEEBE_NAMESPACE}taskDefinition")
    }
    assert {
        "evaluate-forecast",
        "prepare-internal",
        "prepare-information",
        "prepare-staff",
        "send-preparedness-notice",
    }.issubset(task_types)


def test_forecast_business_steps_remain_model_only() -> None:
    root = ET.parse(BPMN_PATH).getroot()
    for activity_id in (
        "Activity_ProcessDmiForecast",
        "Activity_DefineLocationCategory",
    ):
        activity = root.find(f".//{BPMN_NAMESPACE}task[@id='{activity_id}']")
        assert activity is not None
        assert activity.find(f"{BPMN_NAMESPACE}extensionElements") is None


def test_bpmn_references_resolve_and_alert_clear_terminates_escalation() -> None:
    root = ET.parse(BPMN_PATH).getroot()
    ids = [element.attrib["id"] for element in root.iter() if "id" in element.attrib]
    assert len(ids) == len(set(ids))
    known_ids = set(ids)

    for attribute in ("sourceRef", "targetRef", "messageRef"):
        for element in root.iter():
            reference = element.attrib.get(attribute)
            if reference is not None:
                assert reference in known_ids, f"Unresolved {attribute}: {reference}"

    clear_event = root.find(
        f".//{BPMN_NAMESPACE}endEvent[@id='Event_AlertCleared']"
    )
    assert clear_event is not None
    assert clear_event.attrib["name"] == "Preparedness episode closed"
    assert len(clear_event.findall(f"{BPMN_NAMESPACE}incoming")) == 3

    receive_events = [
        event
        for event in root.findall(f".//{BPMN_NAMESPACE}intermediateCatchEvent")
        if event.attrib.get("id", "").startswith("Event_WaitFor")
    ]
    assert len(receive_events) == 3
    assert all(
        event.find(
            f"{BPMN_NAMESPACE}messageEventDefinition[@messageRef='Message_AlertLevelUpdated']"
        )
        is not None
        for event in receive_events
    )


def test_refresh_decision_flows_directly_to_episode_routing() -> None:
    root = ET.parse(BPMN_PATH).getroot()

    decision_flow = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_19the4q']"
    )
    assert decision_flow is not None
    assert decision_flow.attrib["sourceRef"] == "Activity_13pukxc"
    assert decision_flow.attrib["targetRef"] == "Gateway_1gvrtgp"
    assert root.find(
        f".//{BPMN_NAMESPACE}exclusiveGateway[@id='Gateway_DecisionStatus']"
    ) is None
    assert root.find(
        f".//{BPMN_NAMESPACE}endEvent[@id='Event_DecisionUnavailable']"
    ) is None
    default_flow = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_18hv9r2']"
    )
    assert default_flow is not None
    assert default_flow.attrib["name"] == "No new episode opened"
    refresh_end = root.find(
        f".//{BPMN_NAMESPACE}endEvent[@id='Event_0xg4iaz']"
    )
    assert refresh_end is not None
    assert refresh_end.attrib["name"] == "No new episode opened; refresh complete"


def test_police_callback_is_not_added_as_a_bpmn_service_task() -> None:
    root = ET.parse(BPMN_PATH).getroot()
    task_types = {
        task_definition.attrib.get("type")
        for task_definition in root.findall(f".//{ZEEBE_NAMESPACE}taskDefinition")
    }

    assert not {
        "notify-police",
        "mobilize-police",
        "evacuate-citizens",
    }.intersection(task_types)
