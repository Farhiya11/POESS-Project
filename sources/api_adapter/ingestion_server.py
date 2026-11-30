import asyncio
import logging
from datetime import datetime, timedelta
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import cache
from typing import Literal
from uuid import UUID

import requests
from constants import POLL_INTERVAL_SECONDS, REPLAY_MAX_DAYS, STATION_ID
from dmi import DMIClient, DMIParseError, DMIRequestError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from scripts.mock_ingest import run_scenario
from service import (
    DecisionSinkError,
    IngestionService,
    ObservationSinkError,
    PreparednessDecisionForwarder,
    WaterLevelObservationForwarder,
)

log = logging.getLogger("ingestion_server")


@cache
def ingestion() -> IngestionService:
    return IngestionService(
        DMIClient(),
        PreparednessDecisionForwarder(),
        WaterLevelObservationForwarder(),
    )


async def poll_forever() -> None:
    while True:
        for job in (
            ingestion().ingest_observations,
            ingestion().ingest_forecast,
        ):
            try:
                log.info("%s -> %s", job.__name__, await asyncio.to_thread(job))
            except (
                DMIRequestError,
                DMIParseError,
                DecisionSinkError,
                ObservationSinkError,
            ):
                log.exception("%s failed, retrying next round", job.__name__)
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    task = asyncio.create_task(poll_forever())
    yield
    task.cancel()


app = FastAPI(title="DMI Ingestion Service", lifespan=lifespan)


class ReplayRequest(BaseModel):
    start: datetime
    end: datetime
    station_id: str = STATION_ID
    as_live: bool = False
    interval_seconds: float = 0.0


class IngestionResponse(BaseModel):
    sent: int
    skipped_duplicates: int = 0
    forecast_count: int | None = None
    refresh_id: str | None = None


class MockScenarioRequest(BaseModel):
    scenario: Literal["approve", "reject"]
    run_id: UUID


@app.exception_handler(DMIRequestError)
@app.exception_handler(DMIParseError)
async def dmi_error(_: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=502, content={"error": "dmi", "detail": str(error)})


@app.exception_handler(DecisionSinkError)
async def decision_sink_error(_: Request, error: DecisionSinkError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"error": "sink", "detail": str(error)})


@app.exception_handler(ObservationSinkError)
async def observation_sink_error(
    _: Request, error: ObservationSinkError
) -> JSONResponse:
    return JSONResponse(status_code=502, content={"error": "sink", "detail": str(error)})


@app.get("/health")
def health() -> dict[str, str]:
    service = ingestion()
    return {
        "status": "ok",
        "decision_sink": service.decision_forwarder.decision_sink_url,
        "observation_sink": service.observation_forwarder.observation_sink_url,
    }


@app.post("/ingest/observations", response_model_exclude_none=True)
def ingest_observations() -> IngestionResponse:
    result = ingestion().ingest_observations()
    return IngestionResponse(
        sent=result.sent,
        skipped_duplicates=result.skipped_duplicates,
    )


@app.post("/ingest/forecast", response_model_exclude_none=True)
def ingest_forecast() -> IngestionResponse:
    result = ingestion().ingest_forecast()
    return IngestionResponse(
        sent=result.sent,
        forecast_count=result.forecast_count,
        refresh_id=result.refresh_id,
    )


@app.post("/demo/scenario", response_model=None)
def demo_scenario(body: MockScenarioRequest) -> dict[str, str] | JSONResponse:
    try:
        case_id = run_scenario(
            body.scenario, "30336", ingestion().observation_forwarder.observation_sink_url,
            "http://communication:5001/dcr/cases", run_id=body.run_id.hex,
        )
    except (ObservationSinkError, TimeoutError, ValueError, requests.RequestException) as error:
        log.exception("Mock scenario failed")
        return JSONResponse(status_code=502, content={"error": str(error)})
    return {"case_id": case_id}


@app.post("/replay/observations", response_model_exclude_none=True)
def replay_observations(body: ReplayRequest) -> IngestionResponse:
    if body.end <= body.start:
        raise HTTPException(status_code=422, detail="end must be after start")
    if body.end - body.start > timedelta(days=REPLAY_MAX_DAYS):
        raise HTTPException(status_code=422, detail=f"window can be at most {REPLAY_MAX_DAYS} days")
    if not 0 <= body.interval_seconds <= 60:
        raise HTTPException(status_code=422, detail="interval_seconds must be between 0 and 60")
    result = ingestion().replay_observations(
        body.station_id, body.start, body.end, body.as_live, body.interval_seconds
    )
    return IngestionResponse(sent=result.sent)
