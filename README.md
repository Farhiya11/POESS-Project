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
to the event-log service and forwards them to integration for the DCR flow.
Integration asks Siddhi's graph-independent decision app to evaluate the
observation and its episode state. Forecasts are submitted separately as complete refreshes to
`POST http://siddhi:7077/forecast-refreshes`. Siddhi evaluates each refresh,
including the full forecast and policy snapshots in its result, and sends the
decision to `POST http://communication:5001/preparedness_decision`.
The integration service does not evaluate forecast thresholds; it manages
preparedness episodes and starts or updates the Camunda process. Refresh
outcomes, episode transitions, and Camunda preparedness task outcomes are sent
back to Siddhi at `POST http://siddhi:7072/middleman`, then forwarded to the
event-log service. Logging is fail-open: callback failures are reported in the
communication or Siddhi service logs and do not fail alert handling or a
Camunda task.
The Siddhi container installs the `siddhi-script-js` extension to run the
refresh evaluator in the Siddhi application.
`PREPAREDNESS_DECISION_SINK_URL` can override the adapter's default Siddhi
refresh endpoint when running outside the Compose network.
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
location is reported as an error. The adapter sends the policy JSON to Siddhi
with each refresh; the adapter does not evaluate it.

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
actions, including operational notice, are currently simulations; no public
warning or evacuation is automatically performed.

## Prerequisites    

- Docker Engine or Docker Desktop
- Docker Compose
- DCR Graph credentials when using the DCR service

## Configuration

The preparedness/Camunda stack does not require DCR credentials:

```powershell
docker compose up --build -d
```

The automatic DCR flow needs the DCR profile to process above-threshold
observations; without it, DCR start attempts are reported as upstream errors.
Forecast-driven Camunda decisions remain separate.

To enable DCR, put its credentials in the repository-root `.env` file and
start the `dcr` Compose profile:

```text
DCR_GRAPH_TITLE=P3-Naive
DCR_USERNAME=...
DCR_PASSWORD=...
```

```powershell
docker compose --profile dcr up --build -d
```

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
buttons send demo observations via the adapter and Siddhi. Each run has its
own episode, separate from real data and other demos, and creates a real DCR
simulation. The buttons are disabled until the run finishes or fails. Dashboard
state, including the latest DMI reading and demo status, is lost on integration
restart; DCR simulations and event logs are not deleted by the restart.
If only integration restarts, the reading may remain empty until the adapter
forwards a new observation because the adapter skips readings it already sent.

Start the DCR stack including the adapter:

```sh
docker compose --profile dcr up -d --build
```

These commands use credentials from the root `.env`. If your credentials
are in `pais/dcr/microservice/.env` instead, add
`--env-file pais/dcr/microservice/.env --env-file .env` immediately after
`docker compose` in the command.

With the adapter's Python dependencies installed, send mock observations:

```sh
python3 sources/api_adapter/scripts/mock_ingest.py --scenario approve
python3 sources/api_adapter/scripts/mock_ingest.py --scenario reject
docker compose logs communication | grep 'DCR executed\|DCR episode closed'
```

The approve script waits for A3, A4, then A7 → A9 → A10 and the simulated
declaration sequence ending in A45. The reject script uses the implausible
value 1500 cm and waits for A7 → A9 → A11, without declaration events.
Both send two below-threshold readings and wait for `finished`; the output
includes the simulation name. The log shows `DCR executed` with the rule,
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

New files are separated by process engine under
`event_logs_service/service/logs/`:

```text
bpmn/json/  bpmn/xes/
dcr/json/   dcr/xes/
```

Preparedness and Camunda callback events go under `bpmn`; DCR callbacks and the
DCR water-level monitoring events go under `dcr`. Existing files in the old
top-level `logs/` and `XES/` folders are left in place.

Each file name starts with the log service start time in `EVENT_LOG_TIMEZONE`,
including its UTC offset (for example, `261128_193800+0100`). Compose defaults
to `Europe/Copenhagen`; set `EVENT_LOG_TIMEZONE` in the root `.env` to another
IANA timezone when running from a PC in a different timezone. Event timestamps
inside JSON and XES remain UTC and include `+00:00`.

The XES logs can be imported into ProcessDoctor for conformance checking once a
matching DCR compliance model has been selected. This repository does not yet
document a compliance model for each implemented process or automate the
ProcessDoctor check. The broader course deliverables (six distinct process
models, student ownership, and identification of a knowledge-intensive
process) must be documented separately; event logging alone does not establish
them. The observation and forecast feeds currently both come from DMI, so
confirm whether the course counts these as two event sources or expects two
distinct source systems. Follow the event logger live with:

```powershell
docker compose logs -f event_logs_service
```
```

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
docker compose up --build -d
```

Check that the containers are running:

```sh
docker compose ps
```

On the first start, wait until `zeebe`, `siddhi`, and `communication` show
`healthy` before submitting events; the full stack can take a few minutes to
initialize.

Submit an event through the API adapter (the expected JSON fields are
`order_id` and `action`):


By default it sends `order-001` with the `PlaceOrder` action. Supply different
values as arguments:

```sh
python3 scripts/client.py order-002 CancelOrder
```

The adapter forwards the event to Siddhi at `/customer`. In Camunda mode,
Siddhi routes it to the communication service, which deploys and runs the BPMN
process. Open [Camunda Operate](http://localhost:8081/operate) to inspect
process instances. View service logs with:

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
