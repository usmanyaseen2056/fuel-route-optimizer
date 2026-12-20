"""Fuel purchase optimisation on a fixed route.

Problem
-------
Stations lie at known mile markers along the route, each with a price.
The tank holds `max_range / mpg` gallons. Choose where to stop and how many
gallons to buy at each stop so that the trip is completed at minimum cost.

Algorithm ("fill-or-not-to-fill", provably optimal for a fixed route)
--------------------------------------------------------------------
At the current station *i*:

* If a cheaper station (or the destination) is reachable on a full tank,
  buy **only enough** to reach the first such station, then go there.
* Otherwise **fill the tank** here (this is the cheapest fuel in range) and
  drive to the cheapest station within range.

This exchange-argument greedy is known to be optimal when the route is fixed
and prices are linear (Khuller, Malekian & Mestre, "To fill or not to fill",
2007). `tests/test_optimizer.py` cross-checks it against a brute-force
dynamic programme on thousands of random instances.

Complexity: O(n * k) where k = stations within one tank range (tiny), so a
cross-country trip with a few hundred candidate stations takes < 1 ms.
"""

from dataclasses import dataclass, field

EPS = 1e-9


class InfeasibleRouteError(ValueError):
    """A stretch of road longer than the vehicle range has no station."""

    def __init__(self, gap_start_mile, gap_miles, message=None):
        self.gap_start_mile = gap_start_mile
        self.gap_miles = gap_miles
        super().__init__(
            message or
            f"No fuel station within range after mile {gap_start_mile:.0f} "
            f"(next gap is {gap_miles:.0f} miles)."
        )


@dataclass
class Stop:
    mile: float
    price: float
    ref: object = None  # caller's payload (e.g. station row)


@dataclass
class Purchase:
    stop: Stop
    gallons: float
    fuel_on_arrival: float

    @property
    def cost(self):
        return self.gallons * self.stop.price


@dataclass
class Plan:
    purchases: list = field(default_factory=list)

    @property
    def total_gallons(self):
        return sum(p.gallons for p in self.purchases)

    @property
    def total_cost(self):
        return sum(p.cost for p in self.purchases)


def _prepare(stops, total_miles):
    return sorted((s for s in stops if -EPS <= s.mile <= total_miles + EPS),
                  key=lambda s: (s.mile, s.price))


def optimal_plan(stops, total_miles, max_range, mpg, start_fuel=0.0) -> Plan:
    """Minimum-cost fueling plan. `stops[0]` should be at mile 0 if the tank
    starts empty (the caller adds the origin station there)."""
    capacity = max_range / mpg
    nodes = _prepare(stops, total_miles)
    dest = Stop(total_miles, float("-inf"))  # cheaper than anything: we never buy past it
    nodes.append(dest)
    n = len(nodes)

    plan = Plan()
    fuel = start_fuel
    i = 0
    if nodes[0].mile > fuel * mpg + EPS:
        raise InfeasibleRouteError(0.0, nodes[0].mile)
    fuel -= nodes[0].mile / mpg  # drive to the first node (0 if it is at mile 0)

    while nodes[i] is not dest:
        here = nodes[i]
        reach = here.mile + max_range + EPS

        # first strictly cheaper station (or the destination) within range
        nxt = None
        j = i + 1
        while j < n and nodes[j].mile <= reach:
            if nodes[j].price < here.price:
                nxt = j
                break
            j += 1

        arrival = fuel
        if nxt is not None:
            need = (nodes[nxt].mile - here.mile) / mpg
            buy = max(0.0, need - fuel)
            target = nxt
        else:
            in_range = [k for k in range(i + 1, n) if nodes[k].mile <= reach]
            if not in_range:
                gap = (nodes[i + 1].mile - here.mile) if i + 1 < n else 0.0
                raise InfeasibleRouteError(here.mile, gap)
            # cheapest in range; on ties prefer the farthest (fewer stops)
            target = min(in_range, key=lambda k: (nodes[k].price, -nodes[k].mile))
            buy = capacity - fuel

        if buy > EPS:
            plan.purchases.append(Purchase(here, buy, arrival))
        fuel = fuel + buy - (nodes[target].mile - here.mile) / mpg
        i = target

    return plan


def consolidate(plan: Plan, capacity: float, min_gallons: float) -> Plan:
    """Make the plan driver-friendly: remove stops that buy only a few gallons.

    The mathematical optimum sometimes says "stop for 1.2 gallons" just because
    the next stretch of road is expensive. A real truck would not stop for that.
    Each purchase smaller than `min_gallons` is moved to a neighbouring stop:

    * backward - buy it at the previous stop, if the tank there has room;
    * forward  - buy it at the next stop, if the truck still arrives there with
      fuel to spare.

    Whichever option is cheaper is used (usually a few cents). Tank limits are
    always respected, so the plan stays drivable.
    """
    if min_gallons <= 0:
        return plan
    ps = [Purchase(p.stop, p.gallons, p.fuel_on_arrival) for p in plan.purchases]
    changed = True
    while changed:
        changed = False
        for i, p in enumerate(ps):
            if p.gallons >= min_gallons or len(ps) == 1:
                continue
            g = p.gallons
            options = []
            if i > 0:
                prev = ps[i - 1]
                if prev.fuel_on_arrival + prev.gallons + g <= capacity + EPS:
                    options.append((g * (prev.stop.price - p.stop.price), "back"))
            if i + 1 < len(ps):
                nxt = ps[i + 1]
                # Without this purchase we reach `nxt` with g fewer gallons; in
                # between, the tank only drains, so this check covers every mile.
                if p.fuel_on_arrival + EPS >= 0 and nxt.fuel_on_arrival - g >= -EPS:
                    options.append((g * (nxt.stop.price - p.stop.price), "fwd"))
            if not options:
                continue
            _, where = min(options)
            if where == "back":
                prev = ps[i - 1]
                ps[i - 1] = Purchase(prev.stop, prev.gallons + g, prev.fuel_on_arrival)
            else:
                nxt = ps[i + 1]
                ps[i + 1] = Purchase(nxt.stop, nxt.gallons + g, nxt.fuel_on_arrival - g)
            del ps[i]
            changed = True
            break
    return Plan(ps)


def naive_plan(stops, total_miles, max_range, mpg, start_fuel=0.0) -> Plan:
    """Baseline most drivers use: drive until the tank would not reach the next
    station, then fill up at whatever station is there (price ignored).
    Never buys more than is needed to finish, so totals are comparable."""
    capacity = max_range / mpg
    nodes = _prepare(stops, total_miles)
    total_need = total_miles / mpg

    plan = Plan()
    fuel = start_fuel
    if not nodes or nodes[0].mile > fuel * mpg + EPS:
        raise InfeasibleRouteError(0.0, nodes[0].mile if nodes else total_miles)
    fuel -= nodes[0].mile / mpg
    i = 0
    while True:
        here = nodes[i]
        remaining = total_need - here.mile / mpg
        if fuel * mpg + EPS >= total_miles - here.mile:
            break  # can finish without buying
        buy = min(capacity, remaining) - fuel
        if buy > EPS:
            plan.purchases.append(Purchase(here, buy, fuel))
            fuel += buy
        if fuel * mpg + EPS >= total_miles - here.mile:
            break
        reach = here.mile + fuel * mpg + EPS
        k = i
        while k + 1 < len(nodes) and nodes[k + 1].mile <= reach:
            k += 1
        if k == i:
            gap = nodes[i + 1].mile - here.mile if i + 1 < len(nodes) else total_miles - here.mile
            raise InfeasibleRouteError(here.mile, gap)
        fuel -= (nodes[k].mile - here.mile) / mpg
        i = k
    return plan
