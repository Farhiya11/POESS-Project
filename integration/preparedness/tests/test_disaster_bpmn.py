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
        "prepare-internal",
        "prepare-information",
        "prepare-staff",
        "send-preparedness-notice",
        "notify-police",
        "mobilize-police",
        "evacuate-citizens",
    }.issubset(task_types)


def test_dmi_forecast_decision_flow_is_preserved_in_the_camunda_process() -> None:
    root = ET.parse(BPMN_PATH).getroot()
    dmi_participant = root.find(
        f"{BPMN_NAMESPACE}collaboration/"
        f"{BPMN_NAMESPACE}participant[@name='DMI']"
    )
    assert dmi_participant is not None
    assert dmi_participant.attrib["processRef"] == "Process_1"

    dmi_process = root.find(f"{BPMN_NAMESPACE}process[@id='Process_1']")
    assert dmi_process is not None
    assert dmi_process.find(
        f".//{BPMN_NAMESPACE}task[@name='DMI Calculate Forecasts']"
    ) is not None

    for activity_id in (
        "Activity_ProcessDmiForecast",
        "Activity_DefineLocationCategory",
    ):
        assert root.find(
            f".//{BPMN_NAMESPACE}task[@id='{activity_id}']"
        ) is not None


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


def test_refresh_decision_gates_preparedness_escalation() -> None:
    root = ET.parse(BPMN_PATH).getroot()

    start = root.find(
        f".//{BPMN_NAMESPACE}startEvent[@id='Event_0wbkhnd']"
    )
    assert start is not None
    assert start.attrib["name"] == "Receive DMI forecast refresh"
    start_flow = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_0yv9yn7']"
    )
    assert start_flow is not None
    assert start_flow.attrib["sourceRef"] == "Event_0wbkhnd"
    assert start_flow.attrib["targetRef"] == "Activity_ProcessDmiForecast"

    decision_wait = root.find(
        f".//{BPMN_NAMESPACE}intermediateCatchEvent[@id='Activity_13pukxc']"
    )
    assert decision_wait is not None
    decision_message = root.find(
        f"{BPMN_NAMESPACE}message[@name='PreparednessDecisionReceived']"
    )
    assert decision_message is not None
    decision_subscription = decision_message.find(
        f"{BPMN_NAMESPACE}extensionElements/"
        f"{ZEEBE_NAMESPACE}subscription"
    )
    assert decision_subscription is not None
    assert decision_subscription.attrib["correlationKey"] == "=refreshId"

    warning_flow = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_0ivxll3']"
    )
    assert warning_flow is not None
    assert warning_flow.attrib["targetRef"] == "Activity_0mki0iy"
    assert "transition" in warning_flow.find(
        f"{BPMN_NAMESPACE}conditionExpression"
    ).text
    warning_gateway = root.find(
        f".//{BPMN_NAMESPACE}exclusiveGateway[@id='Gateway_1gvrtgp']"
    )
    assert warning_gateway is not None
    assert warning_gateway.attrib["default"] == "Flow_18hv9r2"
    no_episode_flow = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_18hv9r2']"
    )
    assert no_episode_flow is not None
    assert no_episode_flow.attrib["targetRef"] == "Event_0xg4iaz"
    no_episode_end = root.find(
        f".//{BPMN_NAMESPACE}endEvent[@id='Event_0xg4iaz']"
    )
    assert no_episode_end is not None
    assert no_episode_end.attrib["name"] == "No new episode opened; refresh complete"


def test_police_response_is_a_called_child_process() -> None:
    root = ET.parse(BPMN_PATH).getroot()
    preparedness_process = root.find(
        f"{BPMN_NAMESPACE}process[@id='Process_0q7dfku']"
    )
    assert preparedness_process is not None
    call_activity = preparedness_process.find(
        f".//{BPMN_NAMESPACE}callActivity[@id='Activity_CallPoliceProcess']"
    )
    assert call_activity is not None
    assert call_activity.attrib["name"] == "Police response"
    called_element = call_activity.find(
        f"{BPMN_NAMESPACE}extensionElements/"
        f"{ZEEBE_NAMESPACE}calledElement"
    )
    assert called_element is not None
    assert called_element.attrib["processId"] == "Process_1os6m0w"
    assert called_element.attrib["bindingType"] == "deployment"

    police_process = root.find(
        f"{BPMN_NAMESPACE}process[@id='Process_1os6m0w']"
    )
    assert police_process is not None
    assert police_process.attrib["isExecutable"] == "true"
    assert police_process.find(f"{BPMN_NAMESPACE}startEvent") is not None
    police_participant = root.find(
        f"{BPMN_NAMESPACE}collaboration/"
        f"{BPMN_NAMESPACE}participant[@name='Police']"
    )
    assert police_participant is not None
    assert police_participant.attrib["processRef"] == "Process_1os6m0w"

    operational_to_police = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_OperationalToPolice']"
    )
    assert operational_to_police is not None
    assert operational_to_police.attrib["sourceRef"] == "Activity_0qi7v05"
    assert (
        operational_to_police.attrib["targetRef"]
        == "Activity_CallPoliceProcess"
    )
    police_to_gateway = root.find(
        f".//{BPMN_NAMESPACE}sequenceFlow[@id='Flow_1gxpw5b']"
    )
    assert police_to_gateway is not None
    assert police_to_gateway.attrib["sourceRef"] == "Activity_CallPoliceProcess"
    assert police_to_gateway.attrib["targetRef"] == "Gateway_OperationalLevel"
    police_message_flow = root.find(
        f".//{BPMN_NAMESPACE}messageFlow[@id='Flow_02voijo']"
    )
    assert police_message_flow is not None
    assert police_message_flow.attrib["sourceRef"] == "Activity_CallPoliceProcess"
    assert police_message_flow.attrib["targetRef"] == "Participant_1as45dg"

    service_task_types = {
        task.attrib["id"]: task.find(
            f"{BPMN_NAMESPACE}extensionElements/{ZEEBE_NAMESPACE}taskDefinition"
        ).attrib["type"]
        for task in police_process.findall(f"{BPMN_NAMESPACE}serviceTask")
    }
    assert service_task_types == {
        "Activity_0cm1sv1": "notify-police",
        "Activity_PoliceMobilized": "mobilize-police",
        "Activity_1gauuio": "evacuate-citizens",
    }

    task_types = {
        task_definition.attrib.get("type")
        for task_definition in root.findall(f".//{ZEEBE_NAMESPACE}taskDefinition")
    }
    assert {
        "notify-police",
        "mobilize-police",
        "evacuate-citizens",
    }.issubset(task_types)
