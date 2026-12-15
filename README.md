# POESS Flood Process Architecture

This repository contains a service-oriented flood-response architecture. External
data enters through an API adapter, Siddhi performs complex event processing, the
integration service routes canonical events to Camunda or DCR, and the logging
service produces process logs for conformance analysis.

## Quick start

1. Install Docker Desktop (or Docker Engine with the Compose plugin) and
   Python 3.
2. Copy `env.example` to `.env` in the repository root and fill in your DCR
   Graphs login. `.env` is ignored by Git, so every developer creates their own:

   ```text
   DCR_GRAPH_TITLE=P3-Naive
   DCR_USERNAME=<your DCR Graphs username>
   DCR_PASSWORD=<your DCR Graphs password>
   ```

   Without DCR credentials the stack still starts and the Camunda (BPMN)
   preparedness flow works; only the DCR steps fail and are reported as
   upstream errors.
3. Build and start all services from the repository root:

   ```sh
   python3 scripts/compose_build.py --detach    # Windows: python scripts\compose_build.py --detach
   ```

   Always use this script instead of `docker compose up --build`. It gives
   every build a unique version ID, which is used in the event-log file names.
   It always includes the `dcr` profile.
4. Wait until the containers are running and healthy. The first start can take
   a few minutes:

   ```sh
   docker compose ps
   ```

5. Open the user interfaces listed in [Where to find the UI](#where-to-find-the-ui).
6. Optional: run the end-to-end preparedness test. It sends staged forecasts
   through Siddhi and checks the Camunda escalation and the event logs:

   ```sh
   ./scripts/PreparednessFlowTest.sh --open-operate    # Linux / macOS
   .\scripts\PreparednessFlowTest.ps1                  # Windows PowerShell
   ```

7. Stop the stack:

   ```sh
   docker compose down
   ```

## Where to find the UI

| UI | URL | What it shows |
| --- | --- | --- |
| DCR dashboard | <http://localhost:5001/dcr> | Latest DMI reading for Copenhagen Harbour, its threshold and decision, tracked DCR cases, and the **Simulate surge: approve / reject** demo buttons. |
| Camunda Operate | <http://localhost:8081/operate> | Running and finished BPMN instances of the Disaster Attention Protocol (`Coastal Preparedness Response`) and its `Police response` child process. If asked to log in, try the Camunda default `demo` / `demo`. |
| Conformance checker | <http://localhost:5010/conformance> | Token-replay conformance of BPMN XES logs against the deployed model. |
| Compliance checker | <http://localhost:5010/compliance> | Requirement compliance reports for BPMN preparedness logs. |

Useful JSON endpoints:

- <http://localhost:5001/dcr/cases>: DCR cases tracked by integration.
- <http://localhost:5002/graphs>: DCR graph titles available to your account.
- <http://localhost:5001/health> and <http://localhost:5000/health>: health of
  integration and the API adapter.

Generated logs and reports are written to `event_logs_service/service/logs/`
on your machine (see [Reading the logs](#reading-the-logs)).

The Siddhi ports (7071 to 7077) are `POST`-only event inputs, not web pages.
Opening one in a browser returns `Request type is not a type of POST`.

## Structure

```text
POESS-Project
├── docker-compose.yml        all services
├── env.example               template for the root .env
├── cep/apps/                 Siddhi applications
├── event_logs_service/       event logging, conformance and compliance
│   ├── service/
│   ├── conformance/
│   └── compliance/
├── integration/              routes events to Camunda or DCR; DCR dashboard
├── pais/
│   ├── bpmn/microservice/    Camunda BPMN models
│   └── dcr/                  DCR microservice, SDK and engine
├── scripts/                  build wrapper and end-to-end test scripts
└── sources/api_adapter/      DMI Open Data adapter
```

## Responsibilities

- `cep` runs the Siddhi event-processing application.
- `sources/api_adapter` polls the DMI Open Data API for water-level observations
  and forecasts and sends them to Siddhi.
- `integration` routes events to Camunda or DCR and normalizes callbacks.
- `pais/bpmn/microservice` contains the Camunda BPMN process.
  - bpmn files should follow the naming convention `P<number>-<name-of-process>.bpmn`.
- `pais/dcr/microservice` communicates with DCR Graph.
- `event_logs_service/service` stores JSON and XES process logs;
  `event_logs_service/conformance` and `event_logs_service/compliance` serve the
  checker pages.

## Preparedness warning decisions

The API adapter polls DMI for measured water levels every 10 minutes and sends
each new observation to Siddhi at
`POST http://siddhi:7076/water-level-observations`. `DcrDecisionApp` logs these
readings to the event-log service and forwards them to integration for the DCR
flow. Integration asks the same Siddhi app's graph-independent decision
endpoint to evaluate the observation and its episode state. Observations do
not affect forecast-driven preparedness decisions. The adapter sends each
complete forecast refresh, including its policy snapshot and a stable
`refresh_id`, directly to Siddhi at
`POST http://siddhi:7077/forecast-refreshes`. Siddhi evaluates the forecast and
posts its decision to Integration at
`POST http://communication:5001/preparedness_decision`. Integration manages
the warning episode and Camunda process; it does not calculate forecast
thresholds.
A decision that opens a warning starts one Camunda parent process. Later
decisions for the same active location update or clear that same episode and
process; a clear decision ends the episode. A `NONE` decision with no active
episode starts a short-lived standalone Camunda process that follows the
existing no-new-episode path and ends without escalation. The restored BPMN
retains the DMI refresh entry, forecast/category tasks, and the
`PreparednessDecisionReceived` wait correlated by `refreshId`. Integration
starts the existing process for an opened warning or a standalone no-warning
refresh and publishes that decision to the wait; later alert-level changes are
correlated to the warning parent by `caseId`. Warning episodes remain on one
parent process, while standalone refresh processes do not create warning
episodes. The BPMN collaboration still depicts the DMI-to-process path, while
live forecast refreshes go from the adapter directly to Siddhi.
The full and randomized preparedness simulations bypass DMI and post synthetic
refreshes directly to the same Siddhi endpoint with `origin=simulation`. They
exercise the same Siddhi decision callback and Integration episode/process
handling as DMI-origin refreshes. Poll a refresh at
`GET http://communication:5001/preparedness/refreshes/<refresh_id>` for its
decision, process instance ID/state, and case identity.
Forecast evaluation and category events include `payload:origin` (`simulation`
or `dmi`) and `payload:process_mode` (`parent` for the opening refresh and
`shared` for later refreshes in that episode, `standalone` for no-warning
refreshes without an active episode, or `none` when no process is started).
Simulation origin alone does not exclude a trace from parent-process replay;
only forecast-evaluation and category events from shared simulation refreshes
are filtered out.
Optional callback logging is fail-open, while required trace events are errors
if they cannot be stored. Opening-warning and standalone no-warning refreshes
record durable completed activities for `Process and evaluate DMI forecast`
and `Determine location-specific DMI warning category`, matching the restored
BPMN. Evidence from later shared refreshes is retained as audit data rather
than replayed as repeated parent-process activities. Siddhi returns the
preparedness level and DMI warning category in one refresh-correlated callback.
Integration events have stable event IDs, so callback retries do not duplicate
stored events. Required worker activity events must be persisted before the
process trace is sealed.
The Siddhi container installs the `siddhi-script-js` extension to run the
refresh evaluator in the Siddhi application.
`SIDDHI_FORECAST_INPUT_URL` can override the adapter's Siddhi forecast input
endpoint when running outside the Compose network.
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
each refresh and posts it directly to Siddhi for evaluation.

The integration deploys `PREPAREDNESS_WARNING_BPMN_FILE` (default
`pais/bpmn/microservice/Disaster_Attention_Protocol_camunda.bpmn`). The disaster process ID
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
- Python 3, to run `scripts/compose_build.py`
- DCR Graphs credentials for the DCR flow

## Configuration

Settings are read from the repository-root `.env` file (see
[Quick start](#quick-start)). The preparedness/Camunda flow does not need DCR
credentials. The automatic DCR flow needs `DCR_USERNAME` and `DCR_PASSWORD` to
process above-threshold observations; without them, DCR start attempts are
reported as upstream errors. Forecast-driven Camunda decisions remain separate.

Use `scripts/compose_build.py` for every build. It creates a unique
application-version ID and builds/starts all Compose services with that same
ID, always including the `dcr` profile; direct `docker compose build` or
`docker compose up --build` bypasses version generation. `--profile` enables an
additional Compose profile and may be repeated.

### Automatic observation-driven DCR

Start the DCR profile as above. Automation is always on; there is no manual
DCR client or dry-run mode. DMI observations travel through Siddhi to
integration, which requests a graph-independent decision from Siddhi, maps
that decision to P3-Naive events and checks the graph before executing.
Start and execute commands go through Siddhi's DCR input and back to
integration; only integration calls the DCR microservice.

`IDLE_TIMEOUT_MINUTES` defaults to 30 and can be lowered for a demo.
The Siddhi service reads the mounted threshold CSV and the
`DCR_STATION_MAP_JSON` Compose setting. The P3-Naive event mapping is in
`integration/dcr_graph.py`; it must match the configured graph.

The confirmed example maps DMI station `30336` to `Københavns Havn` in
`H20_per_Station.csv`, using its `H20` value of 143 cm relative to DVR90.
An observation **above** 143 opens an episode and requests A3. Two
observations that do not exceed the episode's maximum trigger A4 when
pending; A7 is requested on an observation when enabled. After A7, A9
verifies the latest reading and A10 approves it if verification passes and
the current reading is above the threshold; otherwise A11 rejects it.
Verification checks for a finite numeric value, a station in the threshold
CSV, a timestamp no more than 30 minutes old, and a level between -500 and
1000 cm. These range and freshness limits are **demo simplifications, TODO
CONFIRM**, not real safety criteria. Missing or malformed observations are
rejected at the input instead of starting a case.

After A10, the demo simulates the positive assessment, council meeting and
declaration path, including publication activities. It does not actually
obtain statements, convene a council or publish a decision. A11 stops this
path. Two consecutive readings below the threshold close the episode after
A4 and any queued automatic steps; idle time also closes it. The peak count,
close count and idle timeout are demo values marked TODO CONFIRM.
Forecast-only warnings remain in Camunda.

Automatic start and execute commands go through Siddhi's existing DCR input;
an accepted command is not proof of execution. Decisions and executions
are sent back through Siddhi to the DCR event log. Episode state, pending
commands and deduplication are in memory and are lost on integration restart.
Observations for one station wait for its pending DCR command to finish;
the wait times out after two minutes and is reported as an error.
After a restart, do not assume an existing simulation is still tracked.
The dashboard at `http://localhost:5001/dcr` shows the latest real DMI reading
for Copenhagen Harbour, its H20 threshold and the decision, even if no case
was started. Readings older than 30 minutes are marked stale. It also shows
cases tracked by the current integration process and their execution history.
Executed events include their IDs and labels;
labels are retained in memory when executed and may be unavailable if the
graph cannot be read. `http://localhost:5001/dcr/cases` returns the
tracked summary as JSON.

The dashboard's **Simulate surge: approve** and **Simulate surge: reject**
buttons submit demo observations directly to Siddhi. Integration monitors the
resulting DCR case; the adapter is not involved in the demo path. Each run has
its own episode, separate from real data and other demos, and creates a real DCR
simulation. The buttons are disabled until the run finishes or fails. Dashboard
state, including the latest DMI reading and demo status, is lost on integration
restart; DCR simulations and event logs are not deleted by the restart.
If only integration restarts, the reading may remain empty until the adapter
forwards a new observation because the adapter skips readings it already sent.

Start the DCR stack including the adapter:

```sh
python3 scripts/compose_build.py --detach
```

The build wrapper uses credentials from the root `.env`.

Trigger either demo from the dashboard or through the integration API:

```sh
curl -X POST http://localhost:5001/dcr/demo \
  -H "Content-Type: application/json" -d '{"scenario":"approve"}'
curl http://localhost:5001/dcr/demo
docker compose logs communication | grep 'DCR executed\|DCR episode closed'
```

The approve demo waits for A3, A4, then A7 → A9 → A10 and the simulated
declaration sequence ending in A45. The reject demo uses the implausible
value 1500 cm and waits for A7 → A9 → A11, without declaration events.
Both send two below-threshold readings and wait for `finished`. The dashboard
shows the case and simulation names. The log shows `DCR executed` with the rule,
checks and inputs and `DCR episode closed ... finished=True`; each case
should produce one `DCR Case Finished` in JSON and XES. Siddhi forwards logs
asynchronously, so records may arrive out of order. Its DCR logging sink waits
and retries on connection errors, but this is not durable delivery: HTTP 202
does not guarantee a record reached the logger. Inspect Siddhi logs if records
are missing.
Delete each demo simulation afterwards using its printed simulation name:

```sh
curl -X DELETE "http://localhost:5002/simulations/CASE_ID"
```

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
Case IDs are offered as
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
simulation refresh and its parent-process activities remain eligible when in
the selected scope, regardless of origin. Traces not evaluated are shown only
as IDs in a collapsed list. Exact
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

### DCR conformance checker

Open `http://localhost:5010/conformance/dcr`, select a DCR XES log and enter
the graph title (for the demo, `P3-Naive`). Optionally choose a case. The DCR
service must be running with access to that graph. For each completed case
with start, finish, and executed-event records, the checker creates a separate
temporary simulation, replays recorded event IDs in timestamp order, checks
whether each event is enabled and whether the final graph state is accepting,
and deletes the temporary simulation. It never changes the original case.
Identical retry records are deduplicated. Incomplete traces and ambiguous
same-time events are not evaluated. New reports show each recorded event ID
with its activity name from the log; older saved reports retain their event
IDs but may not contain names. Run a new check to include the logged names.
Recent cases may still have log records arriving after the case finishes, so
rerun the check if the recorded sequence looks incomplete.

Reports are stored under `event_logs_service/service/logs/reports/dcr/`. This
checks graph control flow only, not the correctness of readings, decisions,
roles, or historical timing. Older logs do not record their graph version, so
replay uses the graph's **current** version and cannot verify it matches the
original. Missing event records cannot reliably be detected. Cleanup failures
are reported with the temporary simulation name for manual removal.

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

### Selecting the DCR graph

The automatic DCR flow uses the graph configured in the repository-root
`.env` file:

```text
DCR_GRAPH_TITLE=P3-Naive
```


The root `.env` is ignored by Git, so create it locally if needed. After
changing the graph, rebuild and start the DCR stack with
`python3 scripts/compose_build.py --detach`. The event mapping
must match the selected graph. You can list available graph titles with:

```sh
curl http://localhost:5002/graphs
```

## Running

See [Quick start](#quick-start) to build and start the stack and
[Where to find the UI](#where-to-find-the-ui) for the pages. To follow the
main service logs:

```sh
docker compose logs -f communication siddhi event_logs_service
```
