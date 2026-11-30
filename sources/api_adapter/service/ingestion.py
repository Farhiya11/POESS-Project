import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from constants import (
    FORECAST_LAT,
    FORECAST_LOCATION_ID,
    FORECAST_LON,
    STATION_ID,
)
from dmi import DMIClient

from .forwarder import (
    PreparednessDecisionForwarder,
    WaterLevelObservationForwarder,
)


@dataclass(frozen=True)
class IngestionResult:
    sent: int
    skipped_duplicates: int = 0
    forecast_count: int | None = None
    refresh_id: str | None = None


class IngestionService:
    """Pulls DMI observations and starts preparedness flows for forecasts.

    Errors from DMI and downstream services are not swallowed.
    """

    def __init__(
        self,
        client: DMIClient,
        decision_forwarder: PreparednessDecisionForwarder,
        observation_forwarder: WaterLevelObservationForwarder,
    ) -> None:
        self.client = client
        self.decision_forwarder = decision_forwarder
        self.observation_forwarder = observation_forwarder
        self._last_observed_at = ""

    def ingest_observations(self) -> IngestionResult:
        sent = skipped = 0
        for observation in self.client.observations(STATION_ID):
            if observation.observed_at <= self._last_observed_at:
                skipped += 1
                continue
            self.observation_forwarder.send_observation(observation.to_event())
            self._last_observed_at = observation.observed_at
            sent += 1
        return IngestionResult(sent=sent, skipped_duplicates=skipped)

    def ingest_forecast(self) -> IngestionResult:
        forecasts = [
            forecast.to_event()
            for forecast in self.client.forecast(
                FORECAST_LOCATION_ID, FORECAST_LON, FORECAST_LAT
            )
        ]
        refresh_id = self.decision_forwarder.send_forecast_refresh(
            FORECAST_LOCATION_ID, forecasts
        )
        return IngestionResult(
            sent=1,
            forecast_count=len(forecasts),
            refresh_id=refresh_id,
        )

    def replay_observations(
        self,
        station_id: str,
        start: datetime,
        end: datetime,
        as_live: bool = False,
        interval_seconds: float = 0.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> IngestionResult:
        """Sends a historic window oldest first. Does not touch the live dedup state.

        With as_live the readings get the current time as observed_at, so the
        downstream freshness checks treat them as live data.
        """
        sent = 0
        for observation in self.client.observations_between(station_id, start, end):
            if sent and interval_seconds:
                sleep(interval_seconds)
            if as_live:
                observation = replace(
                    observation, observed_at=datetime.now(timezone.utc).isoformat()
                )
            self.observation_forwarder.send_observation(observation.to_event())
            sent += 1
        return IngestionResult(sent=sent)
