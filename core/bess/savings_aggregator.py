"""Aggregates persisted DailyView snapshots (DailyViewStore) into week/month/year buckets."""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field, fields
from datetime import date, timedelta

from . import time_utils
from .daily_view_builder import DailyView

VALID_PERIODS = ("day", "week", "month", "year")

DEFAULT_COUNTS: dict[str, int] = {"day": 1, "week": 12, "month": 12, "year": 5}


@dataclass
class DailyTotals:
    """Sums of one or more days' energy/economic fields."""

    priced_periods: int = 0
    unpriced_periods: int = 0
    unverified_comparison_periods: int = 0
    actual_periods: int = 0
    predicted_periods: int = 0
    missing_periods: int = 0
    auxiliary_correction_kwh: float = 0.0
    auxiliary_observed_minutes: int = 0
    electricity_cost: float = 0.0
    network_tax_cost: float = 0.0
    unallocated_import_cost: float = 0.0
    split_price_periods: int = 0
    import_kwh: float = 0.0
    import_eur: float = 0.0
    export_kwh: float = 0.0
    export_eur: float = 0.0
    home_consumption_kwh: float = 0.0
    grid_cost: float = 0.0
    grid_only_cost: float = 0.0
    solar_only_cost: float = 0.0  # cost with solar but no battery (no timing/storage)
    battery_cycle_cost: float = 0.0
    savings_vs_grid_only: float = 0.0
    solar_kwh: float = 0.0
    battery_charged_kwh: float = 0.0
    battery_discharged_kwh: float = 0.0

    @classmethod
    def from_daily_view(cls, view: DailyView) -> DailyTotals:
        periods = [p for p in view.periods if p.data_source == "actual"]
        priced = [
            p
            for p in periods
            if p.economic.price_status == "known"
            or (
                p.economic.price_status == "legacy"
                and (p.economic.buy_price != 0 or p.economic.sell_price != 0)
            )
        ]
        split = [
            p
            for p in priced
            if p.economic.electricity_unit_price is not None
            and p.economic.network_tax_unit_price is not None
        ]
        electricity_cost = sum(
            p.energy.grid_imported * p.economic.electricity_unit_price for p in split
        )
        network_tax_cost = sum(
            p.energy.grid_imported * p.economic.network_tax_unit_price for p in split
        )
        import_kwh = sum(p.energy.grid_imported for p in periods)
        export_kwh = sum(p.energy.grid_exported for p in periods)
        import_eur = sum(p.energy.grid_imported * p.economic.buy_price for p in priced)
        export_eur = sum(p.energy.grid_exported * p.economic.sell_price for p in priced)
        return cls(
            priced_periods=len(priced),
            unpriced_periods=len(periods) - len(priced),
            unverified_comparison_periods=sum(
                p.energy.comparison_basis in ("unverified", "partial_growatt_auxiliary")
                for p in priced
            ),
            auxiliary_correction_kwh=sum(
                p.energy.comparison_auxiliary_kwh for p in priced
            ),
            auxiliary_observed_minutes=sum(
                p.energy.comparison_observed_minutes for p in priced
            ),
            electricity_cost=electricity_cost,
            network_tax_cost=network_tax_cost,
            unallocated_import_cost=sum(
                p.energy.grid_imported * p.economic.buy_price
                for p in priced
                if p.economic.electricity_unit_price is None
                or p.economic.network_tax_unit_price is None
            ),
            split_price_periods=len(split),
            actual_periods=len(periods),
            predicted_periods=sum(p.data_source == "predicted" for p in view.periods),
            missing_periods=sum(
                p.data_source not in ("actual", "predicted") for p in view.periods
            ),
            import_kwh=import_kwh,
            import_eur=import_eur,
            export_kwh=export_kwh,
            export_eur=export_eur,
            home_consumption_kwh=sum(p.energy.home_consumption for p in periods),
            grid_cost=import_eur - export_eur,
            grid_only_cost=sum(p.economic.grid_only_cost for p in priced),
            solar_only_cost=sum(p.economic.solar_only_cost for p in priced),
            battery_cycle_cost=sum(p.economic.battery_cycle_cost for p in priced),
            savings_vs_grid_only=sum(p.economic.grid_only_cost for p in priced)
            - import_eur
            + export_eur,
            solar_kwh=sum(p.energy.solar_production for p in periods),
            battery_charged_kwh=sum(p.energy.battery_charged for p in periods),
            battery_discharged_kwh=sum(p.energy.battery_discharged for p in periods),
        )

    def __add__(self, other: DailyTotals) -> DailyTotals:
        return DailyTotals(
            **{
                f.name: getattr(self, f.name) + getattr(other, f.name)
                for f in fields(self)
            }
        )


@dataclass
class SavingsBucket:
    """One week/month/year of aggregated savings."""

    label: str
    start_date: str
    end_date: str
    day_count: int
    totals: DailyTotals = field(default_factory=DailyTotals)


def _day_bounds(d: date) -> tuple[date, date]:
    return d, d


def _week_bounds(d: date) -> tuple[date, date]:
    start = d - timedelta(days=d.weekday())  # Monday
    return start, start + timedelta(days=6)


def _month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    last_day = calendar.monthrange(d.year, d.month)[1]
    return start, d.replace(day=last_day)


def _year_bounds(d: date) -> tuple[date, date]:
    return date(d.year, 1, 1), date(d.year, 12, 31)


_BOUNDS_FN = {
    "day": _day_bounds,
    "week": _week_bounds,
    "month": _month_bounds,
    "year": _year_bounds,
}


def _bucket_label(period: str, start: date) -> str:
    if period == "day":
        return start.isoformat()
    if period == "week":
        iso_year, iso_week, _ = start.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"
    if period == "month":
        return f"{start.year}-{start.month:02d}"
    return str(start.year)


def _step_back(period: str, bucket_start: date) -> date:
    """Return a reference date inside the previous bucket."""
    if period == "day":
        return bucket_start - timedelta(days=1)
    if period == "week":
        return bucket_start - timedelta(days=7)
    if period == "month":
        return bucket_start - timedelta(days=1)  # last day of the previous month
    return date(
        bucket_start.year - 1, 6, 15
    )  # any date in the prior year works since _year_bounds only reads .year


def build_buckets(
    period: str,
    count: int,
    store,
    today: date | None = None,
    today_view: DailyView | None = None,
) -> list[SavingsBucket]:
    """Build the last `count` buckets of the given period type, oldest first.

    `store` needs only `list_available_dates() -> list[str]` and
    `load_day(day: date) -> DailyView | None` (duck-typed to DailyViewStore).

    `today_view`, if given, is used only for `period="day"` and only for the
    bucket whose single date equals `today` and has no persisted snapshot
    (i.e. today, which is deliberately excluded from the store's listing by
    design — see DailyViewStore.list_available_dates()). It never overrides
    a persisted snapshot.
    """
    if period not in VALID_PERIODS:
        raise ValueError(f"Unknown period type: {period!r}")

    bounds_fn = _BOUNDS_FN[period]
    available_dates = {date.fromisoformat(d) for d in store.list_available_dates()}

    reference_today = today or date.today()
    buckets: list[SavingsBucket] = []
    cursor = reference_today
    for _ in range(count):
        start, end = bounds_fn(cursor)
        days_in_bucket = sorted(d for d in available_dates if start <= d <= end)

        totals = DailyTotals()
        for day in days_in_bucket:
            view = store.load_day(day)
            if view is not None:
                totals = totals + DailyTotals.from_daily_view(view)
        day_count = len(days_in_bucket)

        if (
            period == "day"
            and today_view is not None
            and start == reference_today
            and reference_today not in available_dates
        ):
            totals = totals + DailyTotals.from_daily_view(today_view)
            day_count += 1

        # Count elapsed quarters on entirely absent days as missing too.
        elapsed_end = min(end, reference_today, time_utils.today() - timedelta(days=1))
        expected = sum(
            time_utils.get_period_count(start + timedelta(days=i))
            for i in range(max(0, (elapsed_end - start).days + 1))
        )
        if start <= reference_today <= end and today_view is not None:
            expected += len(today_view.periods)
        totals.missing_periods = max(
            totals.missing_periods,
            expected - totals.actual_periods - totals.predicted_periods,
        )

        buckets.append(
            SavingsBucket(
                label=_bucket_label(period, start),
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                day_count=day_count,
                totals=totals,
            )
        )
        cursor = _step_back(period, start)

    buckets.reverse()
    return buckets


def build_history(store, start: date, end: date, today_view=None, now=None):
    """Measured quarters only; missing quarters never become zero-cost observations."""
    from dataclasses import asdict

    now = now or time_utils.now()
    if start > end or end > now.date():
        raise ValueError("Choose a start date before the end date, no later than today")
    if (end - start).days > 36600:
        raise ValueError("History range must not exceed 100 years")
    rows = []
    total = DailyTotals()
    available = set(store.list_available_dates())
    day = start
    while day <= end:
        expected = (
            time_utils.period_index_in_day(now)
            if day == now.date()
            else time_utils.get_period_count(day)
        )
        view = (
            today_view
            if day == now.date() and today_view is not None
            else (store.load_day(day) if day.isoformat() in available else None)
        )
        if view is not None:
            # Deduplicate by physical quarter, excluding the unfinished quarter.
            unique = {
                p.period: p
                for p in view.periods
                if p.data_source == "actual" and 0 <= p.period < expected
            }
            measured = DailyView(
                date=day,
                periods=list(unique.values()),
                total_savings=0,
                actual_count=len(unique),
                predicted_count=0,
            )
            totals = DailyTotals.from_daily_view(measured)
        else:
            totals = DailyTotals()
        totals.missing_periods = max(0, expected - totals.actual_periods)
        total += totals
        rows.append({"date": day.isoformat(), "totals": asdict(totals)})
        day += timedelta(days=1)
    return {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "totals": asdict(total),
        "days": rows,
    }
