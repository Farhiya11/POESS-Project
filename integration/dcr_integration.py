import json
import math
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests
from dcr_decision import evaluate_observation
from dcr_graph import DCR_RULES
from dcr_runtime import (
    DCR_SERVICE_URL, SIDDHI_CALLBACK_URL, CaseLifecycle, dcr_lifecycles, dcr_lock,
    dcr_simulations, dcr_start_errors, dcr_starts, enabled_events, events_url,
    normalize_dcr_payload, send_callback, simulation_status, state_url,
    station_episodes, station_last_observation, station_locks, upstream_status,
)
from flask import Blueprint, current_app, jsonify, render_template, request

DCR_COMMAND_URL = os.getenv("SIDDHI_DCR_URL", "http://siddhi:7074/customer")
SIDDHI_WATER_LEVEL_URL = os.getenv(
    "SIDDHI_WATER_LEVEL_URL", "http://siddhi:7076/water-level-observations"
)
DCR_GRAPH_TITLE = os.getenv("DCR_GRAPH_TITLE", "").strip()
IDLE_TIMEOUT_MINUTES = float(os.getenv("IDLE_TIMEOUT_MINUTES", "30"))  # TODO CONFIRM
MAX_AUTO_STEPS = 100
dcr_bp = Blueprint("dcr", __name__, template_folder=".")
latest_observation = {}
demo_status = {"state": "idle", "message": "Ready to run a demo."}
demo_lock = threading.Lock()


@dcr_bp.post("/start_dcr_case")
def start_dcr_case():
    data = request.get_json(silent=True)
    result = current_app.make_response(start_dcr_case_data(data))
    try:
        normalized = normalize_dcr_payload(data) if isinstance(data, dict) else {}
        case_id = normalized.get("order_id")
    except ValueError:
        case_id = None
    with dcr_lock:
        if case_id in dcr_starts:
            if result.status_code != 202:
                dcr_start_errors[case_id] = result.get_json() or {"error": "DCR start failed"}
            dcr_starts[case_id].set()
    return result


def start_dcr_case_data(data):
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON object is required", "case_id": None}), 400

    try:
        normalized = normalize_dcr_payload(data)
    except ValueError as error:
        current_app.logger.warning("Invalid DCR start payload: %s", error)
        nested = data.get("event")
        case_id = data.get("order_id")
        if case_id is None and isinstance(nested, dict):
            case_id = nested.get("order_id")
        return jsonify({"error": str(error), "case_id": case_id}), 400
    order_id = normalized["order_id"]
    if not isinstance(order_id, str) or not order_id.strip():
        return jsonify({"error": "order_id must be a non-empty string", "case_id": order_id}), 400
    requested_title = normalized["graph_title"]
    graph_title = requested_title if requested_title is not None else DCR_GRAPH_TITLE
    if not isinstance(graph_title, str) or not graph_title.strip():
        current_app.logger.error("DCR_GRAPH_TITLE is not configured")
        return jsonify({"error": "graph_title is required (or configure DCR_GRAPH_TITLE)", "case_id": order_id}), 400
    graph_title = graph_title.strip()
    current_app.logger.warning(
        "DCR graph resolved: case_id=%s graph_title=%s source=%s",
        order_id, graph_title, "request" if requested_title is not None else "default",
    )

    with dcr_lock:
        if order_id in dcr_simulations:
            return jsonify({"error": "A DCR simulation already exists for order_id", "case_id": order_id}), 409
        dcr_simulations[order_id] = None  # reserve while creating

    try:
        graphs_response = requests.get(f"{DCR_SERVICE_URL}/graphs", timeout=30)
        graphs_response.raise_for_status()
        graphs = graphs_response.json()
        graph = graphs.get(graph_title) if isinstance(graphs, dict) else None
        if not isinstance(graph, dict) or not isinstance(graph.get("id"), int):
            dcr_simulations.pop(order_id, None)
            return jsonify({"error": "Requested graph not found", "case_id": order_id}), 404
        simulation_title = f"POESS integration {uuid.uuid4()}"
        response = requests.post(
            f"{DCR_SERVICE_URL}/simulations",
            json={
                "graph_title": graph_title,
                "simulation_title": simulation_title,
                "reference_name": order_id,
            },
            timeout=30,
        )
        response.raise_for_status()
        created = response.json()
        simulation_name = created.get("name") if isinstance(created, dict) else None
    except requests.RequestException as error:
        current_app.logger.exception("Failed to create a DCR simulation")
        dcr_simulations.pop(order_id, None)
        return jsonify({
            "error": "Failed to create a DCR simulation",
            "case_id": order_id,
            "upstream_status": upstream_status(error),
        }), 502

    if not isinstance(simulation_name, str) or not simulation_name:
        dcr_simulations.pop(order_id, None)
        return jsonify({"error": "DCR response did not contain a simulation name", "case_id": order_id}), 502

    dcr_simulations[order_id] = simulation_name
    try:
        graphs_response = requests.get(f"{DCR_SERVICE_URL}/graphs", timeout=30)
        graphs_response.raise_for_status()
        graphs = graphs_response.json()
    except (requests.RequestException, ValueError) as error:
        current_app.logger.exception("Failed to verify DCR graph for case_id=%s", order_id)
        return jsonify({
            "error": "Simulation created but graph could not be verified",
            "case_id": simulation_name,
            "upstream_status": upstream_status(error),
        }), 502
    matches = [
        title for title, info in graphs.items()
        if isinstance(info, dict)
        and isinstance(info.get("simulations"), dict)
        and simulation_title in info["simulations"]
    ] if isinstance(graphs, dict) else []
    if matches != [graph_title]:
        current_app.logger.error("DCR graph mismatch for case_id=%s", order_id)
        return jsonify({
            "error": "Created simulation graph does not match the requested graph",
            "case_id": simulation_name,
        }), 502
    dcr_lifecycles[order_id] = CaseLifecycle()
    try:
        state = requests.get(state_url(simulation_name), timeout=30)
        state.raise_for_status()
        choices = enabled_events(state)
        accepting = simulation_status(simulation_name) == "finished"
    except (requests.RequestException, ValueError) as error:
        current_app.logger.exception("Failed to inspect the new DCR simulation")
        return jsonify({
            "error": "DCR simulation was created but its state or status could not be read",
            "case_id": simulation_name,
            "upstream_status": upstream_status(error),
        }), 502

    try:
        send_callback(
            order_id,
            simulation_name,
            "DCR Case Started",
            {"enabled_events": choices, "accepting": accepting},
            "running",
        )
    except requests.RequestException as error:
        current_app.logger.exception("DCR simulation started, but callback to Siddhi failed")
        return jsonify({
            "error": "DCR simulation started but callback to Siddhi failed",
            "case_id": simulation_name,
            "upstream_status": upstream_status(error),
        }), 502

    return jsonify({
        "order_id": order_id,
        "case_id": simulation_name,
        "enabled_events": choices,
        "status": "running",
        "accepting": accepting,
    }), 202


@dcr_bp.post("/dcr_event")
def dcr_event():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON object is required", "case_id": None}), 400

    try:
        normalized = normalize_dcr_payload(data)
    except ValueError as error:
        current_app.logger.warning("Invalid DCR event payload: %s", error)
        nested = data.get("event")
        case_id = data.get("order_id")
        if case_id is None and isinstance(nested, dict):
            case_id = nested.get("order_id")
        return jsonify({"error": str(error), "case_id": case_id}), 400
    order_id = normalized["order_id"]
    event_id = normalized["event_id"]
    command_id = normalized["command_id"]
    if not isinstance(order_id, str) or not order_id.strip():
        return jsonify({"error": "order_id must be a non-empty string", "case_id": order_id}), 400
    if not isinstance(event_id, str) or not event_id.strip():
        return jsonify({"error": "event_id must be a non-empty string", "case_id": order_id}), 400
    if not isinstance(command_id, str) or not command_id.strip():
        return jsonify({"error": "An automatic command_id is required", "case_id": order_id}), 400

    simulation_name = dcr_simulations.get(order_id)
    if not simulation_name:
        return jsonify({"error": "No DCR simulation known for order_id", "case_id": order_id}), 404

    lifecycle = dcr_lifecycles.get(order_id)
    if lifecycle is None:
        return jsonify({"error": "DCR case lifecycle is unavailable", "case_id": simulation_name}), 409
    with lifecycle.lock:
        command = lifecycle.pending_command
        if (
            not command or command[0] != event_id or command[1] != command_id
        ):
            current_app.logger.warning("Unknown or duplicate automatic DCR command case_id=%s", order_id)
            return jsonify({"error": "Unknown or duplicate automatic command", "case_id": simulation_name}), 409
        decision = command[2]
        lifecycle.pending_command = None
        if lifecycle.closed or lifecycle.finish_emitted:
            return jsonify({"error": "DCR episode is closed", "case_id": simulation_name}), 409
        if event_id in lifecycle.event_history:
            return jsonify({"error": "DCR event already executed", "case_id": simulation_name}), 409
        if event_id in (DCR_RULES["high_water"], DCR_RULES["peak"]):
            try:
                pending = requests.get(events_url(simulation_name, "/pending"), timeout=30)
                pending.raise_for_status()
            except requests.RequestException as error:
                current_app.logger.exception("Unable to check pending DCR events for %s", order_id)
                return jsonify({"error": "Pending events unavailable", "case_id": simulation_name, "upstream_status": upstream_status(error)}), 502
            pending_ids = {item["id"] for item in enabled_events(pending)}
            if event_id not in pending_ids:
                current_app.logger.warning("Automatic DCR event %s no longer pending for %s", event_id, order_id)
                return jsonify({"error": "Event is no longer pending", "case_id": simulation_name}), 409
        result = execute_dcr_event(order_id, event_id, simulation_name, lifecycle, decision)
        if current_app.make_response(result).status_code == 202:
            try:
                if (
                    event_id in (DCR_RULES["collect"], DCR_RULES["verify"], DCR_RULES["approve"])
                    or event_id in DCR_RULES["declaration"]
                    or (event_id == DCR_RULES["peak"] and lifecycle.closure_decision)
                ):
                    continue_demo(order_id, lifecycle)
                if (
                    not lifecycle.pending_command
                    and DCR_RULES["peak"] in lifecycle.event_history
                    and lifecycle.closure_decision
                ):
                    close_episode(order_id, "below_threshold")
            except (requests.RequestException, ValueError, KeyError) as error:
                current_app.logger.exception("Unable to continue automatic DCR case %s", order_id)
                return jsonify({"error": "Automatic DCR continuation failed", "case_id": simulation_name, "upstream_status": upstream_status(error)}), 502
        return result


def execute_dcr_event(order_id, event_id, simulation_name, lifecycle, decision):
    try:
        before = requests.get(state_url(simulation_name), timeout=30)
        before.raise_for_status()
        enabled = {
            item.get("id"): item
            for item in enabled_events(before)
            if isinstance(item.get("id"), str)
        }
        if event_id not in enabled:
            current_app.logger.warning(
                "DCR event %s not enabled for order_id=%s; enabled=%s",
                event_id, order_id, list(enabled),
            )
            return jsonify({
                "error": "Event is not currently enabled",
                "case_id": simulation_name,
                "enabled_event_ids": list(enabled),
            }), 409

        execute = requests.post(
            events_url(simulation_name),
            json={"event_ids": [event_id]},
            timeout=30,
        )
        execute.raise_for_status()
        lifecycle.event_history.append(event_id)
        label = enabled[event_id].get("label")
        if isinstance(label, str) and label:
            lifecycle.event_labels[event_id] = label
        after = requests.get(state_url(simulation_name), timeout=30)
        after.raise_for_status()
        choices = enabled_events(after)
        accepting = simulation_status(simulation_name) == "finished"
    except (requests.RequestException, ValueError) as error:
        current_app.logger.exception("DCR event execution failed")
        return jsonify({"error": "DCR event failed", "case_id": simulation_name, "upstream_status": upstream_status(error)}), 502

    finished_transition = lifecycle.should_finish(accepting)
    status = "finished" if finished_transition else lifecycle.status
    label = label or event_id
    current_app.logger.warning("DCR executed case_id=%s %s", order_id, json.dumps(decision))
    try:
        send_callback(
            order_id,
            simulation_name,
            label,
            {"executed_event_id": event_id, "enabled_events": choices, "accepting": accepting, **decision},
            status,
            finished_transition,
        )
    except requests.RequestException as error:
        current_app.logger.exception("DCR event executed, but callback to Siddhi failed")
        return jsonify({"error": "Callback to Siddhi failed", "case_id": simulation_name, "upstream_status": upstream_status(error)}), 502

    if finished_transition:
        lifecycle.finish_emitted = True
    return jsonify({
        "case_id": simulation_name,
        "executed_event_id": event_id,
        "enabled_events": choices,
        "status": status,
        "accepting": accepting,
    }), 202


def decision_callback(case_id, station_id, value, threshold, maximum, rule, event, reason, would_execute=None, verification=None):
    payload = {
        "station_id": station_id,
        "observed_value_cm": value,
        "threshold_cm": threshold,
        "running_maximum_cm": maximum,
        "rule_matched": rule,
        "event_executed": event,
        "would_execute": would_execute,
        "reason": reason,
        "verification": verification,
    }
    current_app.logger.warning("DCR decision case_id=%s %s", case_id, json.dumps(payload))
    send_callback(case_id, dcr_simulations.get(case_id) or case_id, "DCR Decision", payload, "running")
    return payload


def submit_event(case_id, lifecycle, event, details):
    command_id = uuid.uuid4().hex
    lifecycle.pending_command = (event, command_id, details)
    try:
        response = requests.post(
            DCR_COMMAND_URL,
            json={"order_id": case_id, "action": "ExecuteDcrEvent", "event_id": event,
                  "graph_title": "", "command_id": command_id},
            timeout=30,
        )
        response.raise_for_status()
    except requests.RequestException:
        lifecycle.pending_command = None
        raise
    current_app.logger.warning(
        "DCR decision case_id=%s %s", case_id,
        json.dumps({**details, "event_executed": None, "would_execute": event,
                    "reason": f"command for {event} accepted by Siddhi; execution pending"}),
    )


def continue_demo(case_id, lifecycle):
    """Queue one demo command; Siddhi returns it to the existing execution route."""
    verification = lifecycle.verification
    if DCR_RULES["collect"] not in lifecycle.event_history:
        event, rule = DCR_RULES["collect"], "observation"
    elif DCR_RULES["verify"] not in lifecycle.event_history:
        event, rule = DCR_RULES["verify"], "demo_verify"
    elif not any(event in lifecycle.event_history for event in (DCR_RULES["approve"], DCR_RULES["reject"])):
        approved = lifecycle.approved
        event = DCR_RULES["approve"] if approved else DCR_RULES["reject"]
        rule = "demo_approve" if approved else "demo_reject"
    elif DCR_RULES["approve"] in lifecycle.event_history:
        event = next((item for item in DCR_RULES["declaration"] if item not in lifecycle.event_history), None)
        rule = "demo_declaration"
    else:
        return

    if event is None:
        return
    response = requests.get(events_url(dcr_simulations[case_id], "/available"), timeout=30)
    response.raise_for_status()
    available = {item["id"] for item in enabled_events(response)}
    reason = "event enabled" if event in available else "event is not enabled"
    if len(lifecycle.event_history) >= MAX_AUTO_STEPS:
        reason = "automatic step limit reached"
    elif lifecycle.pending_command:
        reason = "another automatic command is awaiting Siddhi"
    elif event in available:
        details = {
            "station_id": lifecycle.station_id,
            "observed_value_cm": lifecycle.latest_value,
            "threshold_cm": lifecycle.threshold,
            "running_maximum_cm": lifecycle.maximum,
            "rule_matched": rule,
            "event_executed": event,
            "reason": reason,
            "verification": verification,
        }
        submit_event(case_id, lifecycle, event, details)
        return
    decision_callback(
        case_id, lifecycle.station_id, lifecycle.latest_value, lifecycle.threshold,
        lifecycle.maximum, rule, None, reason, event, verification,
    )


def case_snapshots(include_labels=False):
    cases = []
    with dcr_lock:
        for case_id, lifecycle in dcr_lifecycles.items():
            with lifecycle.lock:
                case = {
                    "id": case_id, "simulation": dcr_simulations.get(case_id), "station": lifecycle.station_id,
                    "value": lifecycle.latest_value, "threshold": lifecycle.threshold,
                    "maximum": lifecycle.maximum, "status": lifecycle.status,
                    "closed": lifecycle.closed, "history": list(lifecycle.event_history),
                    "source": lifecycle.source,
                }
                if include_labels:
                    case["event_labels"] = dict(lifecycle.event_labels)
                cases.append(case)
    return cases


@dcr_bp.get("/dcr/cases")
def dcr_cases():
    return jsonify(case_snapshots())


@dcr_bp.get("/dcr")
def dcr_dashboard():
    cases = case_snapshots(include_labels=True)
    for case in cases:
        try:
            response = requests.get(state_url(case["simulation"]), timeout=30)
            response.raise_for_status()
            for item in response.json():
                event = item.get("event") if isinstance(item, dict) else None
                if isinstance(event, dict) and event.get("id") and event.get("label"):
                    case["event_labels"].setdefault(event["id"], event["label"])
            case["enabled"] = enabled_events(response)
            response = requests.get(events_url(case["simulation"], "/pending"), timeout=30)
            response.raise_for_status()
            case["pending"] = [item["id"] for item in enabled_events(response)]
            case["error"] = None
        except (requests.RequestException, ValueError) as exc:
            current_app.logger.exception("Dashboard could not read DCR case %s", case["id"])
            case["error"] = str(exc)
    with dcr_lock:
        observation = dict(latest_observation)
    if observation:
        observed = datetime.fromisoformat(observation["observed_at"].replace("Z", "+00:00"))
        observation["display_time"] = observed.astimezone(ZoneInfo("Europe/Copenhagen")).strftime("%d %b %Y, %H:%M")
        observation["stale"] = (datetime.now(timezone.utc) - observed).total_seconds() > 1800
    with demo_lock:
        status = dict(demo_status)
    return render_template("dcr_dashboard.html", cases=cases, observation=observation, demo=status)


@dcr_bp.get("/dcr/demo")
def demo_progress():
    with demo_lock:
        return jsonify(demo_status)


def run_demo_scenario(scenario, run_id):
    source = f"mock.{run_id}"
    values = (
        150.0,
        149.0,
        148.0,
        147.0 if scenario == "approve" else 1500.0,
        140.0,
        130.0,
    )
    case_id = None
    for index, value in enumerate(values):
        observed_at = datetime.now(timezone.utc).isoformat()
        response = requests.post(
            SIDDHI_WATER_LEVEL_URL,
            json={
                "event_type": "WaterLevelObserved",
                "station_id": "30336",
                "observed_at": observed_at,
                "sea_level_cm": value,
                "parameter_id": "sealev_dvr",
                "source_system": source,
                "ingested_at": observed_at,
            },
            timeout=30,
        )
        response.raise_for_status()

        expected = {
            0: "A3",
            2: "A4",
            3: "A45" if scenario == "approve" else "A11",
            5: "finished",
        }.get(index)
        if expected:
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                cases = [case for case in case_snapshots() if case.get("source") == source]
                if cases:
                    case = cases[-1]
                    case_id = case["id"]
                    if expected in case["history"] or (
                        expected == "finished" and case["status"] == "finished"
                    ):
                        break
                time.sleep(1)
            else:
                raise TimeoutError(
                    f"DCR case {case_id or '30336'} did not reach {expected}"
                )
        if index < len(values) - 1:
            time.sleep(1)
    return case_id


@dcr_bp.post("/dcr/demo")
def start_demo():
    body = request.get_json(silent=True)
    scenario = body.get("scenario") if isinstance(body, dict) else None
    if scenario not in ("approve", "reject"):
        return jsonify({"error": "Choose approve or reject"}), 400
    with demo_lock:
        if demo_status["state"] == "running":
            return jsonify({"error": "A demo is already running"}), 409
        demo_status.update(state="running", message=f"Running {scenario} demo...")
    app = current_app._get_current_object()
    run_id = uuid.uuid4().hex

    def run():
        try:
            case_id = run_demo_scenario(scenario, run_id)
            with demo_lock:
                demo_status.update(state="finished", message=f"Demo finished: {case_id}")
        except (requests.RequestException, ValueError, TimeoutError, KeyError) as error:
            app.logger.exception("Mock scenario failed")
            with demo_lock:
                demo_status.update(state="error", message=f"Demo failed: {error}")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"state": "running", "message": f"Running {scenario} demo..."}), 202


def close_episode(case_id, reason):
    lifecycle = dcr_lifecycles[case_id]
    with lifecycle.lock:
        if lifecycle.closed:
            return
        accepting = simulation_status(dcr_simulations[case_id]) == "finished"
        lifecycle.closed = True
        finished = lifecycle.should_finish(accepting)
        try:
            send_callback(
                case_id, dcr_simulations[case_id], "DCR Episode Closed",
                {"station_id": lifecycle.station_id, "reason": reason, "accepting": accepting},
                "finished" if finished else "running", finished,
            )
        except requests.RequestException:
            lifecycle.closed = False
            raise
        if lifecycle.timer:
            lifecycle.timer.cancel()
            lifecycle.timer = None
        if finished:
            lifecycle.finish_emitted = True
        current_app.logger.warning(
            "DCR episode closed case_id=%s station_id=%s reason=%s accepting=%s finished=%s",
            case_id, lifecycle.station_id, reason, accepting, finished,
        )


def schedule_idle_close(case_id, lifecycle):
    if IDLE_TIMEOUT_MINUTES <= 0:
        raise ValueError("IDLE_TIMEOUT_MINUTES must be positive")
    if lifecycle.timer:
        lifecycle.timer.cancel()
    app = current_app._get_current_object()
    observed_at = lifecycle.last_observed_at

    def close_if_idle():
        with app.app_context(), dcr_lock, lifecycle.lock:
            if not lifecycle.closed and lifecycle.last_observed_at == observed_at:
                try:
                    if lifecycle.pending_command:
                        schedule_idle_close(case_id, lifecycle)
                    else:
                        decision = evaluate_observation(
                            lifecycle.station_id, lifecycle.latest_value,
                            lifecycle.last_observed_at.isoformat(), lifecycle, idle=True,
                        )
                        if decision["close"]:
                            close_episode(case_id, "idle_timeout")
                except (requests.RequestException, ValueError):
                    app.logger.exception("Failed to close idle DCR case %s", case_id)

    lifecycle.timer = threading.Timer(IDLE_TIMEOUT_MINUTES * 60, close_if_idle)
    lifecycle.timer.daemon = True
    lifecycle.timer.start()


@dcr_bp.post("/dcr_observation")
def dcr_observation():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON object is required", "case_id": None}), 400
    if "event" in data:
        if not isinstance(data["event"], dict):
            return jsonify({"error": "event must be an object", "case_id": None}), 400
        data = data["event"]
    station = data.get("station_id")
    value = data.get("sea_level_cm")
    timestamp = data.get("observed_at")
    source = data.get("source_system") or "unknown"
    if not isinstance(source, str):
        return jsonify({"error": "source_system must be a string", "case_id": station}), 400
    if not isinstance(station, str) or not station or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not isinstance(timestamp, str):
        return jsonify({"error": "station_id, finite sea_level_cm and observed_at are required", "case_id": station}), 400
    episode_key = f"{station}:{source}" if source.startswith("mock.") else station
    with dcr_lock:
        station_lock = station_locks.setdefault(episode_key, threading.Lock())
    with station_lock:
        response = current_app.make_response(process_dcr_observation(station, value, timestamp, source, episode_key))
        if response.status_code >= 400 and source == "dmi.oceanObs" and station == "30336":
            with dcr_lock:
                try:
                    same_observation = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) == datetime.fromisoformat(latest_observation["observed_at"])
                except (ValueError, KeyError):
                    same_observation = False
                if same_observation:
                    latest_observation["decision"] = f"Processing failed: {(response.get_json() or {}).get('error', 'unknown error')}."
        return response


def process_dcr_observation(station, value, timestamp, source, episode_key):
    try:
        observed_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            raise ValueError("observed_at must include a timezone")
        observed_at = observed_at.astimezone(timezone.utc)
    except ValueError as error:
        current_app.logger.warning("Invalid DCR observation timestamp for station %s: %s", station, error)
        return jsonify({"error": str(error), "case_id": station}), 400
    if source == "dmi.oceanObs" and station == "30336":
        with dcr_lock:
            if not latest_observation or observed_at > datetime.fromisoformat(latest_observation["observed_at"]):
                latest_observation.update(
                    station=station, value=value, threshold=None, observed_at=observed_at.isoformat(),
                    decision="Unable to evaluate this observation.",
                )
    try:
        initial_decision = evaluate_observation(station, value, timestamp)
        threshold = initial_decision["threshold"]
    except (requests.RequestException, ValueError, KeyError) as error:
        current_app.logger.exception("Invalid DCR observation for station %s", station)
        return jsonify({"error": str(error), "case_id": station, "upstream_status": upstream_status(error)}), 502

    if source == "dmi.oceanObs" and station == "30336":
        with dcr_lock:
            if latest_observation.get("observed_at") == observed_at.isoformat():
                latest_observation.update(threshold=threshold, decision="Processing observation.")

    start_command = False
    start_signal = None
    with dcr_lock:
        last = station_last_observation.get(episode_key)
        if last is not None and observed_at <= last:
            return jsonify({"status": "duplicate_or_old", "case_id": station_episodes.get(episode_key)}), 202
        case_id = station_episodes.get(episode_key)
        lifecycle = dcr_lifecycles.get(case_id) if case_id else None
        if lifecycle and lifecycle.closed:
            case_id = None
        if not case_id and initial_decision["above_threshold"]:
            prefix = f"demo-{source[5:]}-{station}" if source.startswith("mock.") else f"storm-surge-{station}"
            case_id = f"{prefix}-{observed_at.strftime('%Y%m%dT%H%M%S%fZ')}"
            station_episodes[episode_key] = case_id
            dcr_start_errors.pop(case_id, None)
            start_signal = dcr_starts[case_id] = threading.Event()
            start_command = True
        elif case_id:
            signal = dcr_starts.get(case_id)
            if signal and not signal.is_set():
                start_signal = signal

    if start_command:
        try:
            response = requests.post(
                DCR_COMMAND_URL,
                json={"order_id": case_id, "action": "StartDcrCase", "event_id": "", "graph_title": ""},
                timeout=30,
            )
            response.raise_for_status()
        except requests.RequestException as error:
            current_app.logger.exception("Failed to submit DCR start for %s", case_id)
            with dcr_lock:
                dcr_start_errors[case_id] = {"error": "Failed to submit DCR start to Siddhi"}
                start_signal.set()
                if station_episodes.get(episode_key) == case_id:
                    station_episodes.pop(episode_key)
            return jsonify({"error": "Failed to submit DCR start to Siddhi", "case_id": case_id, "upstream_status": upstream_status(error)}), 502
    if start_signal:
        if not start_signal.wait(timeout=120):
            return jsonify({"error": "DCR start has not completed", "case_id": case_id}), 504
        if case_id in dcr_start_errors:
            with dcr_lock:
                if not dcr_simulations.get(case_id) and station_episodes.get(episode_key) == case_id:
                    station_episodes.pop(episode_key)
            return jsonify({"error": "DCR start failed", "case_id": case_id, "detail": dcr_start_errors[case_id]}), 502

    lifecycle = dcr_lifecycles.get(case_id) if case_id else None
    if lifecycle:
        deadline = time.monotonic() + 120
        while True:
            with lifecycle.lock:
                waiting = lifecycle.pending_command is not None
            if not waiting:
                break
            if time.monotonic() >= deadline:
                current_app.logger.error("Timed out waiting for DCR command for %s", case_id)
                return jsonify({"error": "DCR command is still pending", "case_id": case_id}), 504
            time.sleep(0.1)

    with dcr_lock:
        last = station_last_observation.get(episode_key)
        if last is not None and observed_at <= last:
            return jsonify({"status": "duplicate_or_old", "case_id": station_episodes.get(episode_key)}), 202
        case_id = station_episodes.get(episode_key)
        lifecycle = dcr_lifecycles.get(case_id) if case_id else None
        if lifecycle and lifecycle.closed:
            case_id = None
            lifecycle = None
        if not case_id and not initial_decision["above_threshold"]:
            try:
                decision_callback(f"station-{station}", station, value, threshold, None, "below_threshold", None, "no open episode", verification=initial_decision["verification"])
            except requests.RequestException as error:
                return jsonify({"error": "Decision callback failed", "case_id": station, "upstream_status": upstream_status(error)}), 502
            station_last_observation[episode_key] = observed_at
            if source == "dmi.oceanObs" and latest_observation.get("observed_at") == observed_at.isoformat():
                latest_observation["decision"] = "No DCR case started — reading is at or below the threshold."
            return jsonify({"status": "no_action", "case_id": None}), 202
        if not case_id or not lifecycle:
            return jsonify({"error": "DCR case was not started", "case_id": case_id or station}), 502
        if lifecycle.station_id is None:
            lifecycle.station_id = station
            lifecycle.threshold = threshold
            lifecycle.source = source

        with lifecycle.lock:
            try:
                decision = evaluate_observation(station, value, timestamp, lifecycle)
            except (requests.RequestException, ValueError, KeyError) as error:
                current_app.logger.exception("DCR decision failed for case %s", case_id)
                return jsonify({"error": str(error), "case_id": case_id, "upstream_status": upstream_status(error)}), 502
            lifecycle.last_observed_at = observed_at
            lifecycle.latest_value = value
            lifecycle.maximum = decision["maximum"]
            lifecycle.non_increasing_count = decision["non_increasing_count"]
            lifecycle.below_threshold_count = decision["below_threshold_count"]
            lifecycle.verification = decision["verification"]
            lifecycle.approved = decision["approve"]
            lifecycle.closure_decision = decision["close"]
            schedule_idle_close(case_id, lifecycle)
            station_last_observation[episode_key] = observed_at
            try:
                pending_response = requests.get(events_url(dcr_simulations[case_id], "/pending"), timeout=30)
                pending_response.raise_for_status()
                pending = {item["id"] for item in enabled_events(pending_response)}
                available_response = requests.get(events_url(dcr_simulations[case_id], "/available"), timeout=30)
                available_response.raise_for_status()
                available = {item["id"] for item in enabled_events(available_response)}
                event = None
                rule = "no_action"
                if decision["above_threshold"] and DCR_RULES["high_water"] not in lifecycle.event_history:
                    event, rule = DCR_RULES["high_water"], "above_threshold"
                elif decision["peak"] and DCR_RULES["peak"] not in lifecycle.event_history:
                    event, rule = DCR_RULES["peak"], "peak"
                elif DCR_RULES["collect"] in available and DCR_RULES["collect"] not in lifecycle.event_history:
                    event, rule = DCR_RULES["collect"], "observation"
                if event and (event not in available or (event != DCR_RULES["collect"] and event not in pending)):
                    reason = "event is not pending and enabled" if event != DCR_RULES["collect"] else "event is not enabled"
                    event = None
                elif event and len(lifecycle.event_history) >= MAX_AUTO_STEPS:
                    reason, event = "automatic step limit reached", None
                else:
                    reason = "event eligible" if event else "no matching enabled event"
                details = {
                    "station_id": station, "observed_value_cm": value,
                    "threshold_cm": threshold, "running_maximum_cm": lifecycle.maximum,
                    "rule_matched": rule, "event_executed": event, "reason": reason,
                    "verification": decision["verification"],
                }
                if event:
                    if lifecycle.pending_command:
                        reason, event = "another automatic command is awaiting Siddhi", None
                    else:
                        submit_event(case_id, lifecycle, event, details)
                if not event:
                    decision_callback(case_id, station, value, threshold, lifecycle.maximum, rule, None, reason, event, details["verification"])
                if source == "dmi.oceanObs" and latest_observation.get("observed_at") == observed_at.isoformat():
                    latest_observation["decision"] = (
                        f"DCR case {case_id}: {f'{event} requested' if event else reason}."
                    )
                if DCR_RULES["peak"] in lifecycle.event_history and lifecycle.closure_decision and not lifecycle.pending_command:
                    close_episode(case_id, "below_threshold")
            except (requests.RequestException, ValueError, KeyError) as error:
                current_app.logger.exception("DCR observation failed for case %s", case_id)
                return jsonify({"error": "DCR observation failed", "case_id": case_id, "upstream_status": upstream_status(error)}), 502
        return jsonify({"status": "processed", "case_id": case_id, "event_requested": event}), 202