# POESS Flood Process Architecture

This repository contains a service-oriented flood-response architecture. External
data enters through an API adapter, Siddhi performs complex event processing, the
integration service routes canonical events to Camunda or DCR, and the logging
service produces process logs for conformance analysis.

## Structure

```text
POESS-project
C:.
│   .gitignore
│   docker-compose.yml
│   README.md
│           
├───cep 
│   └───apps
│           
├───event_logs_service
│   └───service
│           
├───integration
├───pais
│   ├───bpmn
│   │   └───microservice
│   │           
│   └───dcr
│       └───microservice
│               
├───scripts
└───sources
    └───api_adapter
```

## Responsibilities

- `cep` runs the Siddhi event-processing application.
- `sources/api_adapter` provides a template HTTP adapter for submitting orders.
- `integration` routes events to Camunda or DCR and normalizes callbacks.
- `pais/bpmn/microservice` contains the Camunda BPMN process.
  - bpmn files should follow the naming convention `P<number>-<name-of-process>.bpmn`.
- `pais/dcr/microservice` communicates with DCR Graph.
- `event_logs_service/service` stores JSON and XES process logs.

## Preparedness warning decisions

The API adapter polls DMI for measured water levels every 10 minutes and sends
each new observation to Siddhi at
`POST http://siddhi:7076/water-level-observations`. Siddhi logs these readings
to the event-log service for monitoring; they do not affect preparedness
decisions. Each forecast refresh starts a parent Camunda process through
`POST http://communication:5001/preparedness/forecast_refreshes`. Behind the
scenes, the communication service submits the complete forecast and policy
snapshots to Siddhi at `POST http://siddhi:7077/forecast-refreshes`. The BPMN
process waits for the correlated preparedness decision delivered through
`POST http://communication:5001/preparedness_decision`; the diagram does not
model Siddhi submission as a process activity. The integration service does
not evaluate forecast thresholds; it manages preparedness episodes and
correlates the decision back to its parent process.
Only a newly opened warning episode enters the embedded Preparedness Escalation
subprocess; later refreshes update or clear the active episode. Refresh
outcomes, episode transitions, and Camunda preparedness task outcomes are sent
back to Siddhi at `POST http://siddhi:7072/middleman`, then forwarded to the
event-log service. Poll a refresh at
`GET http://communication:5001/preparedness/refreshes/<refresh_id>` for its
decision and parent-process status. Scripted multi-stage simulations may include
the same optional `simulation_id` on each refresh to reuse the first refresh's
parent process while an episode is active; use a new ID for each simulation.
Requests without `simulation_id` retain the one-parent-per-refresh behavior.
Forecast evaluation and category events include `payload:origin` (`simulation`
or `dmi`) and `payload:process_mode` (`parent` or `shared`). Conformance replay
keeps the initial parent refresh eligible and excludes repeated
forecast-evaluation/category events from shared simulation refreshes; these
remain visible in the report as excluded simulation events. DMI-origin events
remain eligible when they are in the selected BPMN scope.
Simulation-origin traces are not replayed against a parent-process scope; use
the relevant subprocess scope to evaluate their preparedness activities.
Optional callback logging is fail-open, while audit events
required for process execution are treated as errors if they cannot be stored.
The communication service also writes durable KDI-domain trace events for
`Process and evaluate DMI forecast` and
`Determine location-specific DMI warning category`. Evaluation is recorded as
started at submission and completed only after a validated decision arrives;
failed or disabled evaluations are recorded accordingly. Category
determination is logged only when a validated decision supplies the category.
These are integration-layer trace events and do not add BPMN activities or
change the decision computation. A validated Siddhi result carries the
preparedness level and DMI warning category together in the existing
refresh-correlated `PreparednessDecisionReceived` message; there is no separate
category callback. Integration events have stable event IDs, so callback or
transport retries do not duplicate stored events. Required activity lifecycle
events must be persisted before the process is cancelled or its trace is
scheduled for sealing; if a required event cannot be stored, the process is
cancelled but its trace remains unsealed. The forecast-submission notification
is supplementary audit data and does not gate process completion.
The Siddhi container installs the `siddhi-script-js` extension to run the
refresh evaluator in the Siddhi application.
`PREPAREDNESS_DECISION_SINK_URL` can override the adapter's communication
refresh-ingress endpoint when running outside the Compose network.
`SIDDHI_FORECAST_INPUT_URL` can override the integration service's Siddhi
forecast source endpoint.
`WATER_LEVEL_OBSERVATION_SINK_URL` can override the water-level monitoring
endpoint.

The adapter's built-in `PREPAREDNESS_WARNING_POLICY_JSON` uses the supplied
DMI regional thresholds for the configured Copenhagen forecast location.
Override it to change region mappings or policy measures. It configures
regional warning categories independently from the existing 36-hour forecast
horizon and 6/4/2-hour preparedness cutoffs:

```json
{
  "forecast_horizon_hours": 36,
  "information_lead_hours": 6,
  "state_lead_hours": 4,
  "operational_lead_hours": 2,
  "regions": {
    "inner_danish_waters": {
      "category_1_min_cm": 125,
      "category_2_min_cm": 140,
      "category_3_above_cm": 160
    },
    "west_coast_jutland": {
      "category_1_min_cm": 190,
      "category_2_min_cm": 250,
      "category_3_above_cm": 300
    },
    "wadden_sea": {
      "category_1_min_cm": 240,
      "category_2_min_cm": 300,
      "category_3_above_cm": 400
    }
  },
  "locations": {
    "copenhagen": {
      "region": "inner_danish_waters"
    }
  }
}
```

The built-in policy has this shape. Map each additional monitored location to
the appropriate region. The supplied
overlapping endpoints are assigned to the more severe
category: Category 2 starts at 140/250/300 cm and Category 3 is strictly above
160/300/400 cm, respectively. Thresholds use the same units and reference
basis as the adapter's `sea_level_cm` forecasts.
An unset environment variable uses the built-in policy; setting it to an empty
value disables preparedness-warning decisions.

DMI warning category (`NONE`, `CATEGORY_1`, `CATEGORY_2`, or `CATEGORY_3`) is
kept separate from preparedness level (`INTERNAL`, `INFORMATION`, `STATE`, or
`OPERATIONAL`). Siddhi evaluates both for each complete forecast refresh.
Category and its forecast evidence are passed to Camunda as the
`dmiWarningCategory`, `categoryTimeToCriticalHours`, and
`categoryForecastValueCm` process variables; category changes are delivered
even when the preparedness level is unchanged. An unset policy environment
variable uses the built-in measures; an explicitly empty policy disables
preparedness-warning decisions. Malformed configuration or an unconfigured
location is reported as an error. The adapter packages the policy JSON with
each refresh; communication forwards it to Siddhi for evaluation.

The integration deploys both `BPMN_FILE` (food orders) and
`PREPAREDNESS_WARNING_BPMN_FILE` (disaster attention). The disaster process ID
defaults to `Process_0q7dfku` and can be overridden with
`PREPAREDNESS_WARNING_PROCESS_ID`. Active case IDs, process-instance keys, and
preparedness levels persist in the `preparedness_warning_state` Docker volume at
`/data/preparedness_warning_episodes.json`. A case ID and process
instance are reused while an alert episode remains active. Preparedness-level
and DMI-category updates are correlated to that case, and the BPMN waits for
later preparedness levels, category updates, or an alert-clear update,
including after the operational task has completed. Preparedness worker
actions, including operational notice, are simulations. When the Operational
level is reached, a Call Activity starts the executable `Police response`
process as a linked child execution in Camunda Operate. Separate Zeebe workers
perform police notification, mobilization, and citizen evacuation
(`notify-police`, `mobilize-police`, and `evacuate-citizens`). Their durable
events use the preparedness case ID; parent-process conformance reports them
as out of scope, without requiring an aggregate `Police response` event. No
real police, public-warning, or evacuation actions are performed.

## Prerequisites    

- Docker Engine or Docker Desktop
- Docker Compose
- DCR Graph credentials when using the DCR service

## Configuration

The preparedness/Camunda stack does not require DCR credentials:

```powershell
python scripts/compose_build.py --detach
```

To enable DCR, put its credentials in the repository-root `.env` file and
build and start the `dcr` Compose profile:

```text
DCR_GRAPH_ID=...
DCR_USERNAME=...
DCR_PASSWORD=...
```

```powershell
python scripts/compose_build.py --profile dcr --detach
```

Use `scripts/compose_build.py` for every build. It creates a unique
application-version ID and builds/starts all active Compose services with that
same ID; direct `docker compose build` or `docker compose up --build` bypasses
version generation. The `--profile` option may be repeated for optional
profiles.

### DCR

DCR is event-driven. Starting a case creates a simulation and executes nothing.
You then choose which enabled event to run next.

1. Start a case: with the default graph, or pick one for this case:

   ```powershell
   python3 scripts/client_dcr.py flood-case-001
   python3 scripts/client_dcr.py flood-case-002 --graph "Exact Graph Title"
   ```

   `HTTP 202` means the adapter accepted the event. Processing is asynchronous,
   so wait briefly before checking the case.

2. Find the enabled events: Choose one whose `enabled` value is `true`:

   ```powershell
   curl.exe "http://localhost:5002/simulations/flood-case-001/state?only_events=true"
   ```

   Don't assume a first event ID. Each graph defines its own events and rules.

3. Execute an event: through the same client and adapter route:

   ```powershell
   python3 scripts/client_dcr.py flood-case-001 EVENT_ID
   ```

4. Repeat steps 2 and 3 until the case finishes. Check with:

   ```powershell
   curl.exe http://localhost:5002/simulations/flood-case-001
   ```

   The status becomes `finished` when the graph is done.

The state request is read-only and goes directly to the DCR microservice. Starting
a case and executing events always go through the adapter, Siddhi and the
integration service. After each start or event execution, the integration service
returns the current DCR status (`running` or `finished`) to Siddhi on
`7075/middleman`. Siddhi logs each callback and emits a separate `DCR Case
Finished` event when the DCR simulation has no remaining pending events.

## Reading the logs

There are two places to look.

### Event log (what happened in each case)

The event-log service stores received events as JSON and XES. Preparedness
refresh and episode events include decision evidence and input snapshots.
Camunda task events use the corresponding BPMN task names, with the case ID,
timestamp, role, and task outcome recorded as event data. Active warning events
share the alert episode case ID; refreshes without an active warning use their
refresh ID. DCR callbacks continue to use the DCR simulation case ID.

Preparedness task activities are written directly to the event-log service and
the Zeebe worker waits for the logger's acknowledgement before completing each
task. This prevents a BPMN process from completing with a silently missing task
event. After a clear update is logged, the integration polls the Zeebe REST API;
it seals the trace only after Zeebe reports a terminal process state. A seal is
trace metadata, not a synthetic BPMN activity. Pending completion requests are
persisted so the watcher can resume if the integration service restarts. Each
build started through `scripts/compose_build.py` gives all active, locally built
images one unique application version. The event logger uses that version in
its JSON, XES, and trace-metadata filenames. Restarting existing containers
continues writing to those files; the next wrapped build starts a new set.
Sealing still consolidates a case's events from earlier versioned logs into the
current version's files.

New files are separated by process engine under
`event_logs_service/service/logs/`:

```text
bpmn/json/  bpmn/xes/
dcr/json/   dcr/xes/
```

The `bpmn/json/*_traces.json` sidecar stores active/sealed state and the
process/model identity for each case.

Preparedness and Camunda callback events go under `bpmn`; DCR callbacks and the
DCR water-level monitoring events go under `dcr`. Existing files in the old
top-level `logs/` and `XES/` folders are left in place.

The generated application version is also used as the image tag for each
locally built Compose service. It is not configured in `.env`; the build wrapper
generates it for each build-and-start operation. Existing files are retained,
and sealed traces are consolidated across versioned logs when needed. The
standalone event-log service still accepts the legacy
`EVENT_LOG_CONTAINER_VERSION` environment variable as a fallback when
`POESS_APPLICATION_VERSION` is unset. Event timestamps inside JSON and XES
remain UTC and include `+00:00`.

The DCR XES logs can be imported into ProcessDoctor for DCR process conformance
checking once a matching DCR model has been selected. The repository does not
automate the ProcessDoctor check. The broader course deliverables (six distinct
process models, student ownership, and identification of a knowledge-intensive
process) must be documented separately; event logging alone does not establish
them. The observation and forecast feeds currently both come from DMI, so
confirm whether the course counts these as two event sources or expects two
distinct source systems. Follow the event logger live with:

```powershell
docker compose logs -f event_logs_service
```

### BPMN conformance checker

Open [http://localhost:5010/conformance](http://localhost:5010/conformance) to
choose a conformance checker. Select BPMN to open the existing checker and
choose an XES log, BPMN process/subprocess scope, and optionally one case ID.
The DCR entry is reserved for the upcoming DCR checker. Case IDs are offered as
suggestions for the selected log. The checker only evaluates completed, sealed
traces (or reports a clear error if an
unsealed case is selected). Sealed terminated traces are included in reports
as `not_evaluated` and are not scored as successful or failed control-flow
replays. Process outcome (`COMPLETED` or `TERMINATED`) is reported separately
from preparedness episode state (`open`, `closed`, or `unknown`); process
completion alone does not mean the episode was closed. It verifies the recorded process ID and BPMN SHA-256
against the selected model, then uses PM4Py token-based replay with exact
matching between event names and BPMN task names. Unmatched event names are
reported as unmapped activities and affect replay. Leave the case ID empty to
check all terminal, sealed traces in the selected log. Select the same deployed BPMN
variant used by the integration; another file or revision is rejected.
Paired `started`/`complete` lifecycle records for a BPMN activity replay once,
using the completion event. Failed or unpaired activity lifecycles are
non-conformant. Known forecast-integration audit events are reported as
ignored metadata. Explicit `trace_class` metadata identifies activity, audit,
and out-of-scope events; legacy event-name rules remain for older logs. Police
actions outside the selected process scope are reported separately and are not
replayed, while actions present in the selected BPMN scope remain eligible for
replay. Repeated forecast-evaluation and category events from shared scripted
simulation refreshes are separately listed and excluded from replay; the first
simulation refresh and DMI-origin events remain eligible when in the selected
scope. Simulation-origin traces are excluded from parent-process replay. Traces
not evaluated are shown only as IDs in a collapsed list. Exact
`Preparedness episode closed` events are closure metadata rather than BPMN
activities. Episode state is derived from explicit transitions or a
closure event; absent evidence is reported as `unknown`.

Reports are persisted under
`event_logs_service/service/logs/reports/bpmn/<report-id>/` as `report.json`,
`summary.json`, and `traces.json`. Each report records the selected inputs and
SHA-256 fingerprints of the model and log. The current BPMN checker evaluates
control flow only; it does not evaluate BPMN data conditions. The report's
average conformance score is the mean token-replay trace fitness across
evaluated traces, shown as a percentage; traces marked `not_evaluated` are
excluded. This is a graded score, not the percentage of traces classified as
fully conformant. Parent-process replay inlines embedded subprocesses with
simple start/end boundaries. Call Activities are transparent to parent replay,
and events from called child processes are excluded from the parent control
flow.

### Requirement compliance checker

Requirement compliance is separate from process conformance. Open
[http://localhost:5010/compliance](http://localhost:5010/compliance) and choose
BPMN or DCR. BPMN opens the checker, where you choose a BPMN XES log, preview
cases, optionally select one, and view an HTML report. It checks completed,
sealed traces only. Each trace report shows the recorded preparedness
decision, applicable regional thresholds and lead-time cutoffs, forecast
snapshot, and full policy snapshot alongside the recomputed result. DCR is a
coming-soon page for requirement compliance. The process conformance landing
page at `/conformance` links back to the compliance choices.

The same checker is available as a JSON API for scripts:

```sh
curl -X POST http://localhost:5010/compliance/run \
  -H 'Content-Type: application/json' \
  -d '{"log_file":"dev_process_log.xes"}'
```

Set `case_id` in the JSON body to check one case. The response includes
per-trace and per-rule `compliant`, `non_compliant`, or `not_evaluated` results,
and is saved under
`event_logs_service/service/logs/reports/compliance/bpmn/<report-id>/report.json`.
The compliance report root has separate `bpmn/` and `dcr/` folders. Existing
BPMN process-conformance reports remain under `reports/bpmn/`.
The checker recomputes the preparedness level and DMI warning category from
the forecast and policy snapshots carried by each `PreparednessRefreshEvaluated`
event. It checks that recorded citizen warning or evacuation activities have
forecast evidence of an active preparedness warning. The DCR and BPMN process
conformance checks remain separate from these requirement checks.

Notification deadline and message-content requirements are not evaluated yet:
the event log does not include notification delivery timestamps or message
fields.

The compliance page currently accepts BPMN preparedness logs only. It does not
run requirement checks on DCR logs: DCR callbacks currently record the executed
event ID, enabled events, and simulation status, but do not provide a DCR
requirement ruleset in the compliance report. DCR process conformance remains a
separate ProcessDoctor workflow.

There are two ways to select the DCR graph; you can use both modes in the same
run:

1. Put a default graph title in a repository-root `.env` file. Starts without
   `--graph` use this graph:

```text
DCR_GRAPH_TITLE= Put the title of your own DCR graph
```

2. Pass `--graph "Exact Graph Title"` when starting a case. This selects that
   graph for that case and overrides the `.env` default only for that case. It
   does not change the default for other cases, and the default does not limit
   which other graphs you can select.

The root `.env` is ignored by Git, so create it locally if needed. After
changing the default, apply it by starting or recreating the integration
service with `docker compose up -d --build communication`. You can list exact
graph titles available from the DCR service with:

```sh
curl http://localhost:5002/graphs
```

## Running

Start the services in the background:

```sh
python3 scripts/compose_build.py --detach
```

Check that the containers are running:

```sh
docker compose ps
```

On the first start, wait until `siddhi`, `communication`, and the DCR
`microservice` are ready before submitting events; the full stack can take a
few minutes to initialize.

Start a DCR case through the API adapter. Use a unique case ID and optionally
select a graph; without `--graph`, the configured `DCR_GRAPH_TITLE` is used:

```sh
python3 scripts/client_dcr.py case-001 --graph "Exact Graph Title"
```

Execute an enabled event in that case by providing its event ID:

```sh
python3 scripts/client_dcr.py case-001 A2
```

The adapter forwards these actions to Siddhi, which routes them to the DCR
integration. Open [Camunda Operate](http://localhost:8081/operate) to inspect
preparedness BPMN process instances. View service logs with:

```sh
docker compose logs -f communication siddhi event_logs_service
```

The Siddhi ports are HTTP event inputs, not browser pages. In particular,
`http://localhost:7071/` sends a `GET` to a `POST`-only input and returns
`Request type is not a type of POST`; Siddhi inputs must be called with `POST`.

Stop the stack with:

```sh
docker compose down
```
