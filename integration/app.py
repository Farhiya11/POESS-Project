import asyncio
import os
import threading
from datetime import datetime, timezone

import grpc
import requests
from flask import Flask, jsonify
from pyzeebe import ZeebeClient, ZeebeWorker

from dcr_integration import dcr_bp
from preparedness import PreparednessEpisodeStore, PreparednessWorkflow
from trace_monitor import TraceMonitor
from zeebe_trace_adapter import ZeebeTraceAdapter

ZEEBE_ADDRESS = os.getenv("ZEEBE_ADDRESS", "zeebe:26500")
PREPAREDNESS_WARNING_BPMN_FILE = os.getenv(
    "PREPAREDNESS_WARNING_BPMN_FILE",
    "/bpmn/Disaster_Attention_Protocol_camunda.bpmn",
)
SIDDHI_CALLBACK_URL = os.getenv("SIDDHI_CALLBACK_URL", "http://siddhi:7072/middleman")
<<<<<<< HEAD
SIDDHI_FORECAST_INPUT_URL = os.getenv(
    "SIDDHI_FORECAST_INPUT_URL", "http://siddhi:7077/forecast-refreshes"
)
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
EVENT_LOGGER_URL = os.getenv("EVENT_LOGGER_URL", "http://event_logs_service:5010/log")
EVENT_LOGGER_BASE_URL = os.getenv(
    "EVENT_LOGGER_BASE_URL", "http://event_logs_service:5010"
)
ZEEBE_REST_PROCESS_INSTANCE_URL = os.getenv(
    "ZEEBE_REST_PROCESS_INSTANCE_URL",
    "http://zeebe:8080/v2/process-instances",
)
PREPAREDNESS_WARNING_PROCESS_ID = os.getenv(
    "PREPAREDNESS_WARNING_PROCESS_ID",
    "Process_0q7dfku",
)
PREPAREDNESS_PROCESS_NAME = "Storm Surge Preparedness"
PREPAREDNESS_LOG_TIMEOUT_SECONDS = 2
TRACE_COMPLETION_POLL_INTERVAL_SECONDS = 2
TRACE_COMPLETION_POLL_ATTEMPTS = 150

app = Flask(__name__)
app.register_blueprint(dcr_bp)
client = None
worker = None
event_loop = None
PREPAREDNESS_DEPLOYED_MODEL_SHA256 = None
preparedness_episode_store = PreparednessEpisodeStore()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


zeebe_trace_adapter = ZeebeTraceAdapter(
    process_instance_url=ZEEBE_REST_PROCESS_INSTANCE_URL,
    event_logger_url=EVENT_LOGGER_BASE_URL,
    request_timeout=lambda: PREPAREDNESS_LOG_TIMEOUT_SECONDS,
)
def _schedule_completion_watcher(completion):
    trace_monitor.schedule(completion)


def resume_pending_completion_watchers():
    trace_monitor.resume_pending()


def preparedness_model_sha256():
    return preparedness_workflow.model_sha256()


def emit_preparedness_event(*args, **kwargs):
    return preparedness_workflow.emit_event(*args, **kwargs)


<<<<<<< HEAD
=======
def start_preparedness_warning_process(*args, **kwargs):
    return preparedness_workflow.start_warning_process(*args, **kwargs)


>>>>>>> 3b72730 (Add event log service components and update project structure)
def publish_alert_level(*args, **kwargs):
    return preparedness_workflow.publish_alert_level(*args, **kwargs)


def run_async(coroutine):
    if event_loop is None:
        raise RuntimeError("Communication adapter is not ready")
    future = asyncio.run_coroutine_threadsafe(coroutine, event_loop)
    return future.result(timeout=30)


async def publish_message(name, case_id, variables):
    await client.publish_message(name, str(case_id), variables)


preparedness_workflow = PreparednessWorkflow(
    app,
    http=requests,
    bpmn_file=PREPAREDNESS_WARNING_BPMN_FILE,
    process_id=lambda: PREPAREDNESS_WARNING_PROCESS_ID,
    process_name=PREPAREDNESS_PROCESS_NAME,
    callback_url=lambda: SIDDHI_CALLBACK_URL,
<<<<<<< HEAD
    forecast_input_url=lambda: SIDDHI_FORECAST_INPUT_URL,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    event_logger_url=lambda: EVENT_LOGGER_URL,
    timeout=lambda: PREPAREDNESS_LOG_TIMEOUT_SECONDS,
    now=now_iso,
    get_client=lambda: client,
    get_worker=lambda: worker,
    run_async=run_async,
    publish_message=publish_message,
    deployed_model_sha256=lambda: PREPAREDNESS_DEPLOYED_MODEL_SHA256,
    schedule_completion=_schedule_completion_watcher,
<<<<<<< HEAD
    read_process_status=zeebe_trace_adapter.read_status,
=======
>>>>>>> 3b72730 (Add event log service components and update project structure)
    get_episode_store=lambda: preparedness_episode_store,
    emit_event_callback=lambda *args, **kwargs: emit_preparedness_event(
        *args, **kwargs
    ),
    model_fingerprint=lambda: preparedness_model_sha256(),
<<<<<<< HEAD
=======
    start_process_callback=lambda **kwargs: (
        start_preparedness_warning_process(**kwargs)
    ),
>>>>>>> 3b72730 (Add event log service components and update project structure)
    publish_alert_level_callback=lambda *args, **kwargs: publish_alert_level(
        *args, **kwargs
    ),
)
trace_monitor = TraceMonitor(
    get_pending=lambda: (
        preparedness_episode_store.pending_completion_records()
    ),
    complete=lambda completion: (
        preparedness_episode_store.complete_pending_completion(
            completion["case_id"], completion["process_instance_key"]
        )
    ),
    read_status=zeebe_trace_adapter.read_status,
    seal_trace=zeebe_trace_adapter.seal,
    monitor_id=lambda completion: completion["process_instance_key"],
    logger=app.logger,
    terminal_states={"COMPLETED", "TERMINATED"},
    poll_interval=lambda: TRACE_COMPLETION_POLL_INTERVAL_SECONDS,
    poll_attempts=lambda: TRACE_COMPLETION_POLL_ATTEMPTS,
    now=now_iso,
)


@app.get("/health")
def health():
    if client is None or worker is None:
        return jsonify({"status": "starting"}), 503
    return jsonify({"status": "ok"})


async def deploy_and_work():
    global client, worker, PREPAREDNESS_DEPLOYED_MODEL_SHA256
    for attempt in range(1, 31):
        channel = grpc.aio.insecure_channel(ZEEBE_ADDRESS)
        candidate_client = ZeebeClient(grpc_channel=channel)
        try:
            PREPAREDNESS_DEPLOYED_MODEL_SHA256 = (
                preparedness_workflow.model_sha256()
            )
            alert_deployment = await candidate_client.deploy_process(
                PREPAREDNESS_WARNING_BPMN_FILE
            )
            print(f"[Camunda] Preparedness warning BPMN deployed: {alert_deployment}", flush=True)
            client = candidate_client
            break
        except Exception as error:
            cause = getattr(error, "__cause__", None)
            print(
                f"[Camunda] deployment attempt {attempt} failed: "
                f"{error!r}; cause={cause!r}",
                flush=True,
            )
            await channel.close()
            if attempt == 30:
                raise
            await asyncio.sleep(2)

    worker = ZeebeWorker(grpc_channel=channel)
    preparedness_workflow.task_handlers.register(worker)
    resume_pending_completion_watchers()
    await worker.work()


def serve_http():
    app.run(host="0.0.0.0", port=5001, threaded=True)


async def main():
    global event_loop
    event_loop = asyncio.get_running_loop()
    threading.Thread(target=serve_http, daemon=True).start()
    await deploy_and_work()


if __name__ == "__main__":
    asyncio.run(main())
