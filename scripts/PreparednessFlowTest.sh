#!/usr/bin/env bash

# Runs staged preparedness forecasts through Siddhi and
# verifies the resulting Camunda escalation, KDI audit events, and
# application-versioned event logs.

set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

usage() {
    cat <<'EOF'
Usage: PreparednessFlowTest.sh [--open-operate]

Run the preparedness flow test. Pass --open-operate to open Camunda Operate
before running the test.
EOF
}

fail() {
    printf 'FULL FLOW TEST FAILED: %s\n' "$1" >&2
    printf 'Check that the Docker Compose services are running and healthy.\n' >&2
    exit 1
}

for arg in "$@"; do
    case "$arg" in
        --open-operate)
            if command -v xdg-open >/dev/null 2>&1; then
                xdg-open 'http://localhost:8081' >/dev/null 2>&1 &
            elif command -v open >/dev/null 2>&1; then
                open 'http://localhost:8081' >/dev/null 2>&1 &
            else
                printf 'Open Camunda Operate at http://localhost:8081\n'
            fi
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage >&2
            exit 2
            ;;
    esac
done

for dependency in curl jq docker timeout; do
    command -v "$dependency" >/dev/null 2>&1 || fail "Required command not found: $dependency"
done

get_communication_logs() {
    local output_file error_file status
    output_file="$(mktemp)"
    error_file="$(mktemp)"
    (cd "$REPO_ROOT" && timeout 15s docker compose logs --since=10m --tail=1000 communication) >"$output_file" 2>"$error_file"
    status=$?
    if (( status != 0 )); then
        if (( status == 124 )); then
            rm -f "$output_file" "$error_file"
            return 2
        fi
        GET_LOGS_ERROR="$(cat "$error_file")"
        rm -f "$output_file" "$error_file"
        return 1
    fi
    GET_LOGS_OUTPUT="$(cat "$output_file")"
    rm -f "$output_file" "$error_file"
    return 0
}

send_test_refresh() {
    local location_id="$1"
    local refresh_id="$2"
    local sea_level_cm="$3"
    local lead_time_hours="$4"
    local forecast_json policy_json request_body

    forecast_json="$(jq -cn \
        --arg location_id "$location_id" \
        --argjson sea_level_cm "$sea_level_cm" \
        --argjson lead_time_hours "$lead_time_hours" \
        '[{location_id:$location_id,
           sea_level_cm:$sea_level_cm,
           lead_time_hours:$lead_time_hours}]')"
    policy_json="$(jq -cn \
        --arg location_id "$location_id" \
        '{
          forecast_horizon_hours:36,
          information_lead_hours:6,
          state_lead_hours:4,
          operational_lead_hours:2,
          regions:{
            "test-region":{
              category_1_min_cm:100,
              category_2_min_cm:150,
              category_3_above_cm:200
            }
          },
          locations:{
            ($location_id):{region:"test-region"}
          }
        }')"
    request_body="$(jq -cn \
        --arg refresh_id "$refresh_id" \
        --arg location_id "$location_id" \
        --arg origin "simulation" \
        --arg forecasts_json "$forecast_json" \
        --arg policy_json "$policy_json" \
        '{refresh_id:$refresh_id,
          location_id:$location_id,
          origin:$origin,
          forecasts_json:$forecasts_json,
          policy_json:$policy_json}')"

    if ! curl --silent --show-error --fail --max-time 15 \
        -H 'Content-Type: application/json' \
        -d "$request_body" \
        http://localhost:7077/forecast-refreshes >/dev/null; then
        fail "Could not submit the forecast refresh $refresh_id directly to Siddhi."
    fi
}

wait_for_decision() {
    local refresh_id="$1"
    local stage_name="$2"
    local expected_level="$3"
    local expected_category="$4"
    local expected_transition="$5"
    local attempt response decision_status level category transition
    local process_state process_summary encoded_refresh_id
    encoded_refresh_id="$(jq -rn --arg value "$refresh_id" '$value | @uri')"

    for ((attempt=0; attempt<30; attempt++)); do
        if ! response="$(curl --silent --show-error --fail --max-time 5 \
            "http://localhost:5001/preparedness/refreshes/$encoded_refresh_id" 2>&1)"; then
            fail "Could not read refresh $refresh_id status: $response"
        fi
        decision_status="$(jq -r '.decision_status // empty' <<<"$response" 2>/dev/null)"
        if [[ "$decision_status" == 'decision' ]]; then
            level="$(jq -r '.variables.alertLevel // "unknown"' <<<"$response" 2>/dev/null)"
            category="$(jq -r '.variables.dmiWarningCategory // "unknown"' <<<"$response" 2>/dev/null)"
            transition="$(jq -r '.transition // "unknown"' <<<"$response" 2>/dev/null)"
            REFRESH_CASE_ID="$(jq -r '.case_id // empty' <<<"$response" 2>/dev/null)"
            REFRESH_PROCESS_INSTANCE_KEY="$(jq -r '.process_instance_key // empty' <<<"$response" 2>/dev/null)"
            REFRESH_PROCESS_MODE="$(jq -r '.process_mode // empty' <<<"$response" 2>/dev/null)"
            if [[ -n "$REFRESH_PROCESS_INSTANCE_KEY" ]]; then
                process_state="$(jq -r 'if (.process_state // "") != "" then .process_state else (.process_observation // "unknown") end' <<<"$response" 2>/dev/null)"
                process_summary="Camunda process=$REFRESH_PROCESS_INSTANCE_KEY mode=$REFRESH_PROCESS_MODE state=$process_state"
            else
                process_summary='Camunda process=none'
            fi
            [[ "$level" == "$expected_level" ]] ||
                fail "$stage_name expected alert level $expected_level but received $level."
            [[ "$category" == "$expected_category" ]] ||
                fail "$stage_name expected DMI category $expected_category but received $category."
            [[ "$transition" == "$expected_transition" ]] ||
                fail "$stage_name expected transition $expected_transition but received $transition."
            printf '%s decision received: level=%s category=%s transition=%s; %s\n' \
                "$stage_name" "$level" "$category" "$transition" "$process_summary"
            return 0
        fi
        if [[ "$decision_status" == 'disabled' || "$decision_status" == 'error' ]]; then
            fail "$stage_name refresh ended with decision status $decision_status."
        fi
        sleep 2
    done

    fail "Timed out waiting for the $stage_name decision for refresh $refresh_id."
}

assert_same_simulation_process() {
    local stage_name="$1"
    local expected_case_id="$2"
    local expected_process_instance_key="$3"

    [[ -n "$REFRESH_CASE_ID" && "$REFRESH_CASE_ID" == "$expected_case_id" ]] ||
        fail "$stage_name ran in a different preparedness case."
    [[ -n "$REFRESH_PROCESS_INSTANCE_KEY" && "$REFRESH_PROCESS_INSTANCE_KEY" == "$expected_process_instance_key" ]] ||
        fail "$stage_name started a different parent process instance."
    [[ "$REFRESH_PROCESS_MODE" == 'shared' ]] ||
        fail "$stage_name was not associated with the simulation parent process."
}

wait_for_camunda_tasks() {
    local refresh_id="$1"
    local stage_name="$2"
    shift 2
    local task_names=("$@")
    local attempt line task_name case_id case_pattern
    local -a refresh_task_lines=()
    local -a matched_lines=()
    case_pattern='for case ([^[:space:]]+) \(refresh [^)]*\) at alert level'

    for ((attempt=0; attempt<15; attempt++)); do
        get_communication_logs
        local logs_status=$?
        if (( logs_status != 0)); then
            case "$logs_status" in
                2) fail 'Timed out while reading communication logs.' ;;
                *) fail "Could not read Docker Compose logs: ${GET_LOGS_ERROR:-unknown error}" ;;
            esac
        fi
        refresh_task_lines=()
        matched_lines=()

        mapfile -t refresh_task_lines < <(
            grep -F '[Camunda] Simulating' <<<"$GET_LOGS_OUTPUT" |
                grep -F "(refresh $refresh_id)" || true
        )

        for task_name in "${task_names[@]}"; do
            matched_line=''
            for line in "${refresh_task_lines[@]}"; do
                if [[ "$line" == *"Simulating $task_name for case"* ]]; then
                    matched_line="$line"
                    break
                fi
            done
            if [[ -z "$matched_line" ]]; then
                matched_lines=()
                break
            fi
            matched_lines+=("$matched_line")
        done

        if (( ${#matched_lines[@]} == ${#task_names[@]} )); then
            printf '%s\n' "${matched_lines[@]}"
            case_id=''
            for line in "${matched_lines[@]}"; do
                if [[ "$line" =~ $case_pattern ]]; then
                    if [[ -n "$case_id" && "$case_id" != "${BASH_REMATCH[1]}" ]]; then
                        fail "Camunda tasks did not share one preparedness case ID."
                    fi
                    case_id="${BASH_REMATCH[1]}"
                fi
            done
            [[ -n "$case_id" ]] || fail "Could not identify the preparedness case ID."
            PREPAREDNESS_CASE_ID="$case_id"
            sleep 1
            return 0
        fi
        sleep 2
    done

    fail "Timed out waiting for Camunda to run $stage_name."
}

wait_for_trace_seal() {
    local case_id="$1"
    local attempt response state outcome last_error encoded_case_id activity
    local -a required_activities=(
        'Process and evaluate DMI forecast'
        'Determine location-specific DMI warning category'
        'Internal preparedness'
        'Information preparedness'
        'Staff preparedness'
        'Operational preparedness'
        'PreparednessEpisodeCleared'
    )
    encoded_case_id="$(jq -rn --arg value "$case_id" '$value | @uri')"
    last_error='the trace has not been sealed'

    for ((attempt=0; attempt<150; attempt++)); do
        if response="$(curl --silent --show-error --fail --max-time 5 \
            "http://localhost:5010/traces/bpmn/$encoded_case_id" 2>&1)"; then
            state="$(jq -r '.state // empty' <<<"$response" 2>/dev/null)"
            outcome="$(jq -r '.outcome // empty' <<<"$response" 2>/dev/null)"
            if [[ "$state" == 'sealed' ]]; then
                [[ "$outcome" == 'COMPLETED' ]] ||
                    fail "BPMN process ended with state ${outcome:-unknown}, not COMPLETED."
                for activity in "${required_activities[@]}"; do
                    jq -e --arg activity "$activity" \
                        '(.events // []) | index($activity) != null' \
                        <<<"$response" >/dev/null ||
                        fail "Sealed trace is missing activity: $activity"
                done
                printf 'Completed trace sealed with all expected audit and task activities at %s.\n' \
                    "$(jq -r '.completed_at // "unknown"' <<<"$response")"
                return 0
            fi
            last_error="trace state is ${state:-unknown}"
        else
            last_error="$response"
        fi
        sleep 2
    done

    fail "Timed out waiting for the completed trace to seal: $last_error"
}

verify_application_version_logs() {
    local case_id="$1"
    local version python_check
    python_check="import json,os,pathlib,sys; v=os.getenv('POESS_APPLICATION_VERSION','').strip(); c=sys.argv[1]; r=pathlib.Path('/data/bpmn'); e=r/'json'/f'{v}_events.json'; t=r/'json'/f'{v}_traces.json'; x=r/'xes'/f'{v}_process_log.xes'; paths=[e,t,x]; missing_files=[str(p) for p in paths if not p.is_file()]; events=json.loads(e.read_text(encoding='utf-8')) if e.is_file() else []; case_events=[item for item in events if item.get('case_id')==c]; names={item.get('event') for item in case_events}; required={'Process and evaluate DMI forecast','Determine location-specific DMI warning category'}; missing_events=sorted(required-names); eval_complete=any(item.get('event')=='Process and evaluate DMI forecast' and isinstance(item.get('payload'),dict) and item['payload'].get('lifecycle')=='complete' for item in case_events); category_complete=any(item.get('event')=='Determine location-specific DMI warning category' and isinstance(item.get('payload'),dict) and item['payload'].get('lifecycle')=='complete' for item in case_events); metadata=json.loads(t.read_text(encoding='utf-8')) if t.is_file() else {}; sealed=metadata.get(c,{}).get('state')=='sealed'; good=bool(v and not missing_files and not missing_events and eval_complete and category_complete and sealed); print(v if good else f'verification failed: missing_files={missing_files}, missing_audit_events={missing_events}, evaluation_complete={eval_complete}, category_complete={category_complete}, trace_sealed={sealed}', file=sys.stdout if good else sys.stderr); sys.exit(0 if good else 1)"
    if ! version="$(
        cd "$REPO_ROOT" &&
            docker compose exec -T event_logs_service python -c \
                "$python_check" "$case_id" \
                2>&1
    )"; then
        fail "Could not verify application-versioned BPMN logs for case $case_id: $version"
    fi
    version="${version//$'\r'/}"
    [[ -n "$version" ]] ||
        fail 'The event-log service returned an empty application version.'
    printf 'Application version %s contains the KDI audit events and sealed trace for case %s.\n' \
        "$version" "$case_id"
}

if ! health_response="$(curl --silent --show-error --fail --max-time 5 http://localhost:5001/health 2>&1)"; then
    fail "Could not reach communication health endpoint: $health_response"
fi
health_status="$(jq -r '.status // empty' <<<"$health_response" 2>/dev/null)"
[[ "$health_status" == 'ok' ]] || fail "Communication is not ready (health status: ${health_status:-unknown})."

stamp="$(date +%Y%m%d%H%M%S)$(date +%N 2>/dev/null | cut -c1-3)"
location_id="e2e-test-$stamp"

sea_level_cm=$((150 + RANDOM % 51))
information_lead_hours=$((5 + RANDOM % 2))
state_lead_hours=$((3 + RANDOM % 2))
operational_lead_hours=$((RANDOM % 3))

printf 'Location: %s\n' "$location_id"
printf 'Randomized sea level: %s cm (CATEGORY_2)\n' "$sea_level_cm"
printf 'Checking no-warning handling, staged alert decisions, and automatic clear...\n\n'

refresh_id="e2e-$stamp-none"
send_test_refresh "$location_id" "$refresh_id" 99 1
printf 'Sent NONE forecast: 99 cm at 1 hour with no active warning.\n'
wait_for_decision "$refresh_id" 'no-warning' 'NONE' 'NONE' 'none'
[[ -n "$REFRESH_PROCESS_INSTANCE_KEY" ]] ||
    fail 'The no-warning refresh did not report its Camunda process identity.'
[[ "$REFRESH_PROCESS_MODE" == 'standalone' ]] ||
    fail 'The no-warning refresh did not start a standalone Camunda process.'

refresh_id="e2e-$stamp-information"
send_test_refresh "$location_id" "$refresh_id" "$sea_level_cm" "$information_lead_hours"
printf 'Sent INFORMATION forecast: %s cm at %s hours.\n' "$sea_level_cm" "$information_lead_hours"
wait_for_decision "$refresh_id" 'INFORMATION' 'INFORMATION' 'CATEGORY_2' 'opened'
[[ -n "$REFRESH_CASE_ID" && -n "$REFRESH_PROCESS_INSTANCE_KEY" ]] ||
    fail 'INFORMATION did not report its parent process identity.'
[[ "$REFRESH_PROCESS_MODE" == 'parent' ]] ||
    fail 'INFORMATION did not start the simulation parent process.'
preparedness_case_id="$REFRESH_CASE_ID"
preparedness_process_instance_key="$REFRESH_PROCESS_INSTANCE_KEY"
wait_for_camunda_tasks "$refresh_id" 'INFORMATION' \
    'internalPreparedness' 'informationPreparedness'
[[ "$PREPAREDNESS_CASE_ID" == "$preparedness_case_id" ]] ||
    fail 'INFORMATION task logs do not match the refresh parent process case.'

refresh_id="e2e-$stamp-state"
send_test_refresh "$location_id" "$refresh_id" "$sea_level_cm" "$state_lead_hours"
printf 'Sent STATE forecast: %s cm at %s hours.\n' "$sea_level_cm" "$state_lead_hours"
wait_for_decision "$refresh_id" 'STATE' 'STATE' 'CATEGORY_2' 'escalated'
assert_same_simulation_process 'STATE' "$preparedness_case_id" "$preparedness_process_instance_key"
wait_for_camunda_tasks "$refresh_id" 'STATE' 'staffPreparedness'

refresh_id="e2e-$stamp-operational"
send_test_refresh "$location_id" "$refresh_id" "$sea_level_cm" "$operational_lead_hours"
printf 'Sent OPERATIONAL forecast: %s cm at %s hours.\n' "$sea_level_cm" "$operational_lead_hours"
wait_for_decision "$refresh_id" 'OPERATIONAL' 'OPERATIONAL' 'CATEGORY_2' 'escalated'
assert_same_simulation_process 'OPERATIONAL' "$preparedness_case_id" "$preparedness_process_instance_key"
wait_for_camunda_tasks "$refresh_id" 'OPERATIONAL' \
    'operationalPreparedness' \
    'policeNotification' \
    'policeMobilization' \
    'citizenEvacuation'

refresh_id="e2e-$stamp-clear"
send_test_refresh "$location_id" "$refresh_id" 99 1
printf 'Sent NONE forecast: 99 cm at 1 hour to clear the alert.\n'
wait_for_decision "$refresh_id" 'clear/NONE' 'NONE' 'NONE' 'cleared'
assert_same_simulation_process 'clear/NONE' "$preparedness_case_id" "$preparedness_process_instance_key"
wait_for_trace_seal "$preparedness_case_id"
verify_application_version_logs "$preparedness_case_id"

printf '\nPASS: a no-warning refresh entered its own standalone process; INFORMATION, STATE, OPERATIONAL, and clear/NONE decisions shared one warning parent process; KDI audit events and task activities were logged, the completed warning trace was sealed, and its logs use the active application version.\n'
