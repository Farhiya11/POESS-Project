"""Requirement compliance rules for preparedness warning traces."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from typing import Any


LEVEL_RULE = "Forecast thresholds produce the recorded preparedness level"
CATEGORY_RULE = "Forecast thresholds produce the recorded DMI warning category"
EMERGENCY_RULE = "Citizen warning or evacuation is not activated under normal conditions"


def _parse_json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    return value if isinstance(value, dict) else None


def _parse_json_array(value: Any) -> list[Any] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    return value if isinstance(value, list) else None


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} is not a number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{field} is not a number") from error
    if not math.isfinite(number):
        raise ValueError(f"{field} is not finite")
    return number


def _same_number(actual: Any, expected: float | None) -> bool:
    if expected is None:
        return actual is None
    try:
        return math.isclose(_finite_number(actual, "recorded evidence"), expected, rel_tol=0, abs_tol=1e-9)
    except ValueError:
        return False


def _expected_decision(decision: dict[str, Any]) -> dict[str, Any]:
    """Recompute the decision from the policy and forecast snapshot in its audit event."""
    policy = _parse_json_object(decision.get("policy_json"))
    forecasts = _parse_json_array(decision.get("forecasts_json"))
    location_id = decision.get("location_id")
    if policy is None or forecasts is None or not isinstance(location_id, str):
        raise ValueError("decision is missing policy, forecast, or location evidence")

    locations, regions = policy.get("locations"), policy.get("regions")
    if not isinstance(locations, dict) or not isinstance(regions, dict):
        raise ValueError("policy snapshot has no locations or regional thresholds")
    location = locations.get(location_id)
    region = regions.get(location.get("region")) if isinstance(location, dict) else None
    if not isinstance(region, dict):
        raise ValueError(f"policy has no regional thresholds for {location_id}")

    category_1 = _finite_number(region.get("category_1_min_cm"), "category_1_min_cm")
    category_2 = _finite_number(region.get("category_2_min_cm"), "category_2_min_cm")
    category_3 = _finite_number(region.get("category_3_above_cm"), "category_3_above_cm")
    horizon = _finite_number(policy.get("forecast_horizon_hours", 36), "forecast_horizon_hours")
    information = _finite_number(policy.get("information_lead_hours", 6), "information_lead_hours")
    state = _finite_number(policy.get("state_lead_hours", 4), "state_lead_hours")
    operational = _finite_number(policy.get("operational_lead_hours", 2), "operational_lead_hours")
    if not (category_1 < category_2 < category_3):
        raise ValueError("regional warning thresholds are not increasing")
    if not (horizon >= information >= state >= operational >= 0):
        raise ValueError("forecast horizon and lead cutoffs are not ordered")

    best_level_rank = 0
    best_level_lead = best_level_value = None
    best_category_rank = 0
    best_category_lead = best_category_value = None
    for forecast in forecasts:
        if not isinstance(forecast, dict):
            raise ValueError("forecast snapshot contains a malformed entry")
        if forecast.get("location_id", location_id) != location_id:
            continue
        value = _finite_number(forecast.get("sea_level_cm"), "sea_level_cm")
        lead = _finite_number(forecast.get("lead_time_hours"), "lead_time_hours")
        if lead < 0 or lead > horizon:
            continue

        category_rank = (
            3 if value > category_3 else
            2 if value >= category_2 else
            1 if value >= category_1 else 0
        )
        if category_rank and (
            category_rank > best_category_rank
            or (category_rank == best_category_rank and (best_category_lead is None or lead < best_category_lead))
            or (category_rank == best_category_rank and lead == best_category_lead and value > best_category_value)
        ):
            best_category_rank, best_category_lead, best_category_value = category_rank, lead, value

        if value < category_1:
            continue
        level_rank = (
            4 if lead <= operational else
            3 if lead <= state else
            2 if lead <= information else 1
        )
        if (
            level_rank > best_level_rank
            or (level_rank == best_level_rank and (best_level_lead is None or lead < best_level_lead))
            or (level_rank == best_level_rank and lead == best_level_lead and value > best_level_value)
        ):
            best_level_rank, best_level_lead, best_level_value = level_rank, lead, value

    return {
        "alert_level": ("NONE", "INTERNAL", "INFORMATION", "STATE", "OPERATIONAL")[best_level_rank],
        "time_to_critical_hours": best_level_lead,
        "forecast_value_cm": best_level_value,
        "critical_level_cm": category_1,
        "dmi_warning_category": ("NONE", "CATEGORY_1", "CATEGORY_2", "CATEGORY_3")[best_category_rank],
        "category_time_to_critical_hours": best_category_lead,
        "category_forecast_value_cm": best_category_value,
    }


def _decision_events(trace: dict[str, Any]) -> list[dict[str, Any]]:
    decisions: list[dict[str, Any]] = []
    for event in trace["events"]:
        if event["name"] != "PreparednessRefreshEvaluated":
            continue
        decision = _parse_json_object(event["attributes"].get("payload:decision"))
        if decision:
            decisions.append({"event": event, "decision": decision})
    return decisions


def _decision_evidence(trace: dict[str, Any]) -> list[dict[str, Any]]:
    evidence = []
    recorded_fields = (
        "status",
        "refresh_id",
        "location_id",
        "reason",
        "alert_level",
        "time_to_critical_hours",
        "forecast_value_cm",
        "critical_level_cm",
        "dmi_warning_category",
        "category_time_to_critical_hours",
        "category_forecast_value_cm",
    )
    for entry in _decision_events(trace):
        decision = entry["decision"]
        policy = _parse_json_object(decision.get("policy_json"))
        forecasts = _parse_json_array(decision.get("forecasts_json"))
        location_id = decision.get("location_id")
        location_config = (
            policy.get("locations", {}).get(location_id)
            if policy and isinstance(policy.get("locations"), dict)
            else None
        )
        region_name = (
            location_config.get("region") if isinstance(location_config, dict) else None
        )
        regions = policy.get("regions", {}) if policy else {}
        region = regions.get(region_name) if isinstance(regions, dict) else None
        try:
            expected = _expected_decision(decision)
            validation_error = None
        except ValueError as error:
            expected = None
            validation_error = str(error)

        evidence.append({
            "timestamp": entry["event"].get("timestamp"),
            "recorded_decision": {
                field: decision.get(field)
                for field in recorded_fields
                if field in decision
            },
            "policy_snapshot": policy if policy is not None else decision.get("policy_json"),
            "forecast_snapshot": forecasts if forecasts is not None else decision.get("forecasts_json"),
            "applicable_policy": {
                "location_id": location_id,
                "region": region_name,
                "category_1_min_cm": region.get("category_1_min_cm") if isinstance(region, dict) else None,
                "category_2_min_cm": region.get("category_2_min_cm") if isinstance(region, dict) else None,
                "category_3_above_cm": region.get("category_3_above_cm") if isinstance(region, dict) else None,
                "forecast_horizon_hours": policy.get("forecast_horizon_hours", 36) if policy else None,
                "information_lead_hours": policy.get("information_lead_hours", 6) if policy else None,
                "state_lead_hours": policy.get("state_lead_hours", 4) if policy else None,
                "operational_lead_hours": policy.get("operational_lead_hours", 2) if policy else None,
            },
            "recomputed_decision": expected,
            "validation_error": validation_error,
        })
    return evidence


def _event_datetime(event: dict[str, Any]) -> datetime | None:
    timestamp = event.get("timestamp")
    if not isinstance(timestamp, str):
        return None
    try:
        parsed = datetime.fromisoformat(timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def check_trace_requirements(trace: dict[str, Any]) -> dict[str, Any]:
    """Return requirement-compliance findings for one completed BPMN trace."""
    checks = []
    decisions = _decision_events(trace)
    decision_entries = [
        entry for entry in decisions
        if entry["decision"].get("status") == "decision"
    ]

    if not decision_entries:
        for rule in (LEVEL_RULE, CATEGORY_RULE):
            checks.append({
                "rule": rule,
                "status": "not_evaluated",
                "evidence": "No preparedness decision snapshot was recorded in this trace.",
            })
    for entry in decision_entries:
        decision = entry["decision"]
        refresh_id = decision.get("refresh_id", "unknown refresh")
        try:
            expected = _expected_decision(decision)
        except ValueError as error:
            for rule in (LEVEL_RULE, CATEGORY_RULE):
                checks.append({
                    "rule": rule,
                    "status": "not_evaluated",
                    "evidence": f"{refresh_id}: {error}",
                })
            continue

        for rule, fields in (
            (LEVEL_RULE, ("alert_level", "time_to_critical_hours", "forecast_value_cm", "critical_level_cm")),
            (CATEGORY_RULE, ("dmi_warning_category", "category_time_to_critical_hours", "category_forecast_value_cm")),
        ):
            mismatches = []
            for field in fields:
                actual, expected_value = decision.get(field), expected[field]
                matches = _same_number(actual, expected_value) if field.endswith(("_hours", "_cm")) else actual == expected_value
                if not matches:
                    mismatches.append(f"{field}: recorded {actual!r}, expected {expected_value!r}")
            checks.append({
                "rule": rule,
                "status": "non_compliant" if mismatches else "compliant",
                "evidence": f"{refresh_id}: " + ("; ".join(mismatches) if mismatches else "recorded decision matches the policy snapshot"),
            })

    emergency_actions = [
        event["name"] for event in trace["events"]
        if event["name"].strip().casefold() in {"warn citizens", "evacuate citizens"}
    ]
    if emergency_actions:
        action_statuses = []
        action_evidence = []
        for action in (
            event for event in trace["events"]
            if event["name"].strip().casefold() in {"warn citizens", "evacuate citizens"}
        ):
            action_time = _event_datetime(action)
            prior_decisions = [
                entry for entry in decisions
                if action_time is not None
                and _event_datetime(entry["event"]) is not None
                and _event_datetime(entry["event"]) <= action_time
            ]
            latest = prior_decisions[-1] if prior_decisions else None
            if latest is None or latest["decision"].get("status") != "decision":
                action_statuses.append("not_evaluated")
                action_evidence.append(f"{action['name']}: no usable preceding decision")
                continue
            try:
                expected = _expected_decision(latest["decision"])
            except ValueError:
                action_statuses.append("not_evaluated")
                action_evidence.append(f"{action['name']}: preceding decision evidence is incomplete")
                continue
            if expected["alert_level"] == "NONE":
                action_statuses.append("non_compliant")
                action_evidence.append(f"{action['name']}: preceding decision indicates normal conditions")
            else:
                action_statuses.append("compliant")
                action_evidence.append(f"{action['name']}: preceding decision shows {expected['alert_level']}")
        status = (
            "non_compliant" if "non_compliant" in action_statuses else
            "not_evaluated" if "not_evaluated" in action_statuses else
            "compliant"
        )
        checks.append({
            "rule": EMERGENCY_RULE,
            "status": status,
            "evidence": "; ".join(action_evidence),
        })
    else:
        checks.append({
            "rule": EMERGENCY_RULE,
            "status": "compliant",
            "evidence": "No citizen warning or evacuation activity was recorded.",
        })

    statuses = [check["status"] for check in checks]
    overall = "non_compliant" if "non_compliant" in statuses else "not_evaluated" if "not_evaluated" in statuses else "compliant"
    return {
        "status": overall,
        "checks": checks,
        "decision_evidence": _decision_evidence(trace),
    }


def build_compliance_report(traces: list[dict[str, Any]], log_file: str, case_filter: str = "") -> dict[str, Any]:
    results = []
    for trace in traces:
        findings = check_trace_requirements(trace)
        results.append({
            "case_id": trace["case_id"],
            "status": findings["status"],
            "events": [event["name"] for event in trace["events"]],
            "checks": findings["checks"],
            "decision_evidence": findings["decision_evidence"],
        })
    counts = {
        status: sum(item["status"] == status for item in results)
        for status in ("compliant", "non_compliant", "not_evaluated")
    }
    return {
        "type": "requirement_compliance",
        "source": {"xes_file": log_file, "case_filter": case_filter or None},
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "rules": [LEVEL_RULE, CATEGORY_RULE, EMERGENCY_RULE],
        "notes": [
            "Requirement compliance is evaluated independently of BPMN or DCR process conformance.",
            "Notification deadlines and message contents cannot be evaluated until notification delivery events record timestamps and content fields.",
        ],
        "traces": results,
    }
