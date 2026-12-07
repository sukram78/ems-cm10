"""
ScheduleStore - Storage for all optimization results throughout the day.

Includes JSON persistence to survive restarts.
"""

import json
import logging
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from core.bess.models import OptimizationResult, PeriodData

from . import time_utils

logger = logging.getLogger(__name__)

# Persistence path for strategic intents (survives restart)
PERSIST_PATH = Path("/config/bess_strategic_intents.json")


@dataclass
class StoredSchedule:
    """Container for a stored optimization result with metadata."""

    timestamp: datetime
    optimization_period: int  # Period optimization started from
    optimization_result: OptimizationResult  # Direct storage of OptimizationResult

    def get_total_savings(self) -> float:
        """Get total savings from optimization results."""
        if self.optimization_result.economic_summary is None:
            raise ValueError("OptimizationResult missing economic_summary")
        return self.optimization_result.economic_summary.grid_to_battery_solar_savings


class ScheduleStore:
    """Storage for all optimization results throughout the day.

    Also persists strategic intents to JSON file for restart recovery.
    """

    def __init__(self, persist_path: Path | None = None):
        """Initialize the schedule store.

        Args:
            persist_path: Optional custom path for persistence file (for testing)
        """
        self._schedules: list[StoredSchedule] = []
        self._period_index: dict[datetime, tuple[datetime, PeriodData]] = {}
        self._current_date: date | None = None
        self._persist_path = persist_path or PERSIST_PATH
        self._persisted_intents: dict[int, str] = {}  # period -> intent

        # Load persisted intents on startup
        self._load_from_disk()

        logger.debug("Initialized ScheduleStore")

    def store_schedule(
        self, optimization_result: OptimizationResult, optimization_period: int
    ) -> StoredSchedule:
        """Store a new optimization result.

        Args:
            optimization_result: OptimizationResult from optimize_battery_schedule()
            optimization_period: Period optimization started from (0-95)

        Returns:
            StoredSchedule: The stored schedule object

        Raises:
            ValueError: If parameters are invalid
        """
        # Validate inputs
        if not isinstance(optimization_result, OptimizationResult):
            raise ValueError("optimization_result must be an OptimizationResult object")

        if optimization_period < 0:
            raise ValueError(
                f"optimization_period must be non-negative, got {optimization_period}"
            )

        # Create the stored schedule
        stored_schedule = StoredSchedule(
            timestamp=time_utils.now(),
            optimization_period=optimization_period,
            optimization_result=deepcopy(optimization_result),
        )

        self._prune_old_schedules(stored_schedule.timestamp.date())

        # Add to our list
        self._schedules.append(stored_schedule)
        for period in stored_schedule.optimization_result.period_data:
            if period.timestamp is None:
                continue
            previous = self._period_index.get(time_utils.instant_key(period.timestamp))
            # Stable newest-first lookup keeps the first publication on equal times.
            if previous is None or time_utils.instant_key(
                previous[0]
            ) < time_utils.instant_key(stored_schedule.timestamp):
                self._period_index[time_utils.instant_key(period.timestamp)] = (
                    stored_schedule.timestamp,
                    period,
                )
        self._prune_old_schedules(stored_schedule.timestamp.date())

        # Persist to disk for restart recovery
        self._save_to_disk()

        return stored_schedule

    def _prune_old_schedules(self, today: date) -> None:
        """Keep today's runs and a fallback, plus only relevant indexed periods.

        The index independently preserves yesterday's newest publication for
        today's/future periods until a new plan covers them. It does not retain
        the entire old result or its diagnostic payload.
        """
        latest = max(
            self._schedules,
            key=lambda s: time_utils.instant_key(s.timestamp),
            default=None,
        )
        self._schedules = [
            s
            for s in self._schedules
            if s.timestamp.astimezone(time_utils.TIMEZONE).date() >= today
            or s is latest
        ]
        cutoff = time_utils.instant_key(time_utils.period_start(today, 0))
        self._period_index = {
            key: entry for key, entry in self._period_index.items() if key >= cutoff
        }
        self._current_date = today

    def get_latest_schedule(self) -> StoredSchedule | None:
        """Get the most recently created schedule.

        Returns:
            StoredSchedule | None: Latest schedule, or None if no schedules stored
        """
        if self._current_date != time_utils.today():
            self._prune_old_schedules(time_utils.today())
        if not self._schedules:
            return None

        return max(self._schedules, key=lambda s: time_utils.instant_key(s.timestamp))

    def get_period_data_at(self, timestamp: datetime) -> PeriodData | None:
        """Resolve the PeriodData for an exact timestamp.

        The publication index retains the newest schedule covering each
        timestamp, independent of a schedule's positional anchor.

        Args:
            timestamp: Exact period start time to look up.

        Returns:
            PeriodData | None: Matching period data, or None if no stored
            schedule contains a period at that timestamp.
        """
        entry = self._period_index.get(time_utils.instant_key(timestamp))
        return entry[1] if entry is not None else None

    def get_all_schedules_today(self) -> list[StoredSchedule]:
        """Get all schedules created today.

        Returns:
            list[StoredSchedule]: All schedules for today, ordered by timestamp
        """
        today = time_utils.today()
        today_schedules = [s for s in self._schedules if s.timestamp.date() == today]

        return sorted(
            today_schedules, key=lambda s: time_utils.instant_key(s.timestamp)
        )

    def get_schedule_count(self) -> int:
        """Get total number of stored schedules.

        Returns:
            int: Number of stored schedules
        """
        return len(self._schedules)

    def get_persisted_intent(self, period: int) -> str | None:
        """Get a persisted strategic intent for a period.

        Use this on startup to recover DP-planned intents before new optimization runs.

        Args:
            period: Period index (0-95)

        Returns:
            Strategic intent string if available, None otherwise
        """
        return self._persisted_intents.get(period)

    def _save_to_disk(self) -> None:
        """Persist today's strategic intents to survive restart.

        Stores minimal data: date and period->intent mapping.
        """
        if not self._schedules:
            return

        # Build intent map from the retained period index. Resolved by each
        # period's own timestamp (not optimization_period + index) so the
        # standalone next-day schedule (period_data[i].period is 0..95 same
        # as today's -- only its timestamp carries tomorrow's date) can
        # never overwrite today's persisted intents at the same positional
        # index.
        period_intents: dict[int, str] = {}
        today = time_utils.today()
        for _, period_data in self._period_index.values():
            if (
                period_data.timestamp is not None
                and period_data.timestamp.astimezone(time_utils.TIMEZONE).date()
                == today
            ):
                target_period = time_utils.period_index_in_day(period_data.timestamp)
                period_intents[target_period] = period_data.decision.strategic_intent

        # Store with date for validation on load
        data = {
            "date": time_utils.today().isoformat(),
            "period_intents": {str(k): v for k, v in period_intents.items()},
        }

        try:
            # Ensure parent directory exists
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._persist_path, "w") as f:
                json.dump(data, f, indent=2)
            logger.debug(
                f"Persisted {len(period_intents)} strategic intents to {self._persist_path}"
            )
        except Exception as e:
            logger.warning(f"Failed to persist strategic intents: {e}")

    def _load_from_disk(self) -> None:
        """Load persisted intents on startup.

        Only loads if the persisted file is from today.
        """
        self._persisted_intents = {}

        if not self._persist_path.exists():
            logger.debug("No persisted intents file found")
            return

        try:
            with open(self._persist_path) as f:
                data = json.load(f)

            # Validate date - only use if from today
            stored_date = data.get("date")
            today = time_utils.today().isoformat()
            if stored_date != today:
                logger.info(
                    f"Persisted intents from {stored_date} (not today {today}), discarding"
                )
                return

            # Load period intents
            period_intents = data.get("period_intents", {})
            self._persisted_intents = {int(k): v for k, v in period_intents.items()}
            logger.info(
                f"Loaded {len(self._persisted_intents)} persisted strategic intents from disk"
            )

        except Exception as e:
            logger.warning(f"Failed to load persisted intents: {e}")
