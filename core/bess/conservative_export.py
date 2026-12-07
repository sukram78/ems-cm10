"""Conservative export checks for a replayed Growatt schedule."""

from dataclasses import dataclass

from .models import PeriodData
from .settings import BatterySettings
from .solar_planning import battery_export_floor

MIN_GRID_EXPORT_PROFIT_SEK = 0.50
EPS = 1e-7


@dataclass
class BatteryInventory:
    """Proportionally allocate withdrawals across grid, solar and unknown energy."""

    unknown: float = 0.0
    solar: float = 0.0
    grid: float = 0.0
    grid_cost: float = 0.0

    @property
    def total(self) -> float:
        return self.unknown + self.solar + self.grid

    def reconcile(self, usable: float) -> None:
        if usable < self.total:
            fraction = usable / self.total
            self.unknown *= fraction
            self.solar *= fraction
            self.grid *= fraction
            self.grid_cost *= fraction
        else:
            self.unknown += usable - self.total

    def advance(self, period: PeriodData, settings: BatterySettings) -> None:
        energy = period.energy
        usable = max(0.0, energy.battery_soe_end - settings.min_soe_kwh)
        added = usable - self.total
        attributed = energy.grid_to_battery + energy.solar_to_battery
        if added > EPS and attributed > EPS:
            # Apply the full input cost to the attributable stored increment.
            # Unexplained SOC increases remain unknown.
            stored = min(added, attributed * settings.efficiency_charge)
            grid_stored = stored * energy.grid_to_battery / attributed
            self.solar += stored - grid_stored
            self.grid += grid_stored
            self.grid_cost += (
                energy.grid_to_battery * period.economic.buy_price
                + grid_stored * settings.cycle_cost_per_kwh
            )
        self.reconcile(usable)


def export_restrictions(
    periods: list[PeriodData],
    history: list[PeriodData | None],
    settings: BatterySettings,
    dt: float,
) -> dict[int, float]:
    """Return tighter end-of-period floors for disallowed export candidates."""
    inventory = BatteryInventory()
    blocked = settings.max_soe_kwh + 1.0
    for period in history:
        if period is None or period.data_source != 'actual':
            inventory = BatteryInventory()
        else:
            inventory.reconcile(max(0.0, period.energy.battery_soe_start - settings.min_soe_kwh))
            inventory.advance(period, settings)

    restrictions = {}
    for t, period in enumerate(periods):
        energy = period.energy
        inventory.reconcile(max(0.0, energy.battery_soe_start - settings.min_soe_kwh))
        if energy.battery_to_grid > EPS:
            useful = energy.battery_to_home + energy.battery_to_grid
            withdrawn = max(0.0, energy.battery_soe_start - energy.battery_soe_end)
            # Allocate charging cost and discharge/awake loss proportionally
            # between useful household delivery and battery export.
            too_little_profit = inventory.grid > EPS and (
                period.economic.sell_price
                - inventory.grid_cost / inventory.grid * withdrawn / useful
                < MIN_GRID_EXPORT_PROFIT_SEK - EPS
            )
            if inventory.unknown > EPS or withdrawn <= EPS or too_little_profit:
                restrictions[t] = blocked
            else:
                floor, protected_through = load_first_export_floor(periods, t, settings, dt)
                # A later export must not spend this event's household reserve.
                remaining = periods[protected_through].energy.battery_soe_end
                shortfall = battery_export_floor(settings) - remaining
                if shortfall > EPS:
                    window = range(t + 1, protected_through + 1)
                    if any(periods[i].energy.battery_to_grid > EPS for i in window):
                        for i in window:
                            restrictions[i] = blocked
                    else:
                        floor = max(floor, energy.battery_soe_end + shortfall)
                if energy.battery_soe_end < floor - EPS:
                    restrictions[t] = max(restrictions.get(t, 0.0), min(floor, blocked))
        inventory.advance(period, settings)
    return restrictions


def load_first_export_floor(
    periods: list[PeriodData], t: int, settings: BatterySettings, dt: float,
) -> tuple[float, int]:
    """Budget Load First through the last valuable interval before cheap replenishment."""
    sale = periods[t].economic.sell_price
    base = battery_export_floor(settings)
    awake = settings.awake_power_w / 1000 * dt
    budget = needed = 0.0
    protected_through = t
    for i, later in enumerate(periods[t + 1:], start=t + 1):
        energy = later.energy
        buy = later.economic.buy_price
        refill = (buy / settings.efficiency_charge + settings.cycle_cost_per_kwh) / settings.efficiency_discharge
        if energy.grid_to_battery > EPS and refill + MIN_GRID_EXPORT_PROFIT_SEK <= sale:
            break
        load = min(
            max(0.0, energy.home_consumption - energy.solar_production),
            settings.max_discharge_power_kw * dt,
        )
        if energy.inverter_ac_capacity_kwh is not None:
            load = min(load, max(0.0, energy.inverter_ac_capacity_kwh - energy.solar_production))
        if load <= EPS:
            continue
        stored = load / settings.efficiency_discharge + awake
        budget += stored
        if buy * load > sale * settings.efficiency_discharge * stored:
            needed = budget
            protected_through = i
    return base + needed, protected_through
