from dataclasses import dataclass
from datetime import datetime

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
        self, station_id: str, start: datetime, end: datetime
    ) -> IngestionResult:
        """Sends a historic window oldest first. Does not touch the live dedup state."""
        sent = 0
        for observation in self.client.observations_between(station_id, start, end):
            self.observation_forwarder.send_observation(observation.to_event())
            sent += 1
        return IngestionResult(sent=sent)
