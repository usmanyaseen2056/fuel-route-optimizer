import random

from django.test import SimpleTestCase

from routing.services.optimizer import (
    InfeasibleRouteError, Stop, naive_plan, optimal_plan,
)


def brute_force_dp(stops, total, capacity):
    """Exact DP over integer fuel levels (mpg = 1, integer miles).

    dp[f] = cheapest way to stand at the current node holding f gallons.
    At each node we may buy any amount up to the tank size.
    """
    INF = float("inf")
    nodes = sorted(stops, key=lambda s: s.mile) + [Stop(total, 0.0)]
    dp = [INF] * (capacity + 1)
    dp[0] = 0.0
    for i in range(len(nodes) - 1):
        price = nodes[i].price
        # buying: dp[g] = min over f<=g of dp[f] + (g-f)*price  (prefix scan)
        best = INF
        bought = [INF] * (capacity + 1)
        for g in range(capacity + 1):
            best = min(best + price, dp[g])
            bought[g] = best
        d = nodes[i + 1].mile - nodes[i].mile
        dp = [bought[g + d] if g + d <= capacity else INF for g in range(capacity + 1)]
    return dp[0] if dp[0] < INF else None


class OptimalPlanTests(SimpleTestCase):
    def test_short_trip_buys_only_what_is_needed(self):
        plan = optimal_plan([Stop(0, 3.0)], total_miles=200, max_range=500, mpg=10)
        self.assertAlmostEqual(plan.total_gallons, 20)
        self.assertAlmostEqual(plan.total_cost, 60)

    def test_buys_little_before_a_cheaper_station(self):
        stops = [Stop(0, 4.0), Stop(100, 3.0)]
        plan = optimal_plan(stops, total_miles=400, max_range=500, mpg=10)
        self.assertAlmostEqual(plan.purchases[0].gallons, 10)  # just reach mile 100
        self.assertAlmostEqual(plan.purchases[1].gallons, 30)
        self.assertAlmostEqual(plan.total_cost, 10 * 4 + 30 * 3)

    def test_fills_tank_when_current_station_is_cheapest(self):
        stops = [Stop(0, 3.0), Stop(450, 5.0), Stop(600, 4.0)]
        plan = optimal_plan(stops, total_miles=900, max_range=500, mpg=10)
        self.assertAlmostEqual(plan.purchases[0].gallons, 50)  # full tank at $3
        self.assertAlmostEqual(plan.total_gallons, 90)

    def test_multiple_stops_on_long_trip(self):
        stops = [Stop(m, 3.5) for m in range(0, 2800, 100)]
        plan = optimal_plan(stops, total_miles=2800, max_range=500, mpg=10)
        self.assertAlmostEqual(plan.total_gallons, 280)

    def test_gap_longer_than_range_is_reported(self):
        with self.assertRaises(InfeasibleRouteError):
            optimal_plan([Stop(0, 3.0), Stop(600, 3.0)], total_miles=900, max_range=500, mpg=10)

    def test_matches_exact_dp_on_random_instances(self):
        rng = random.Random(42)
        checked = 0
        for _ in range(3000):
            capacity = rng.randint(3, 12)
            total = rng.randint(1, 60)
            miles = sorted({0} | {rng.randint(1, total) for _ in range(rng.randint(0, 10))})
            stops = [Stop(m, round(rng.uniform(2.5, 6.5), 2)) for m in miles]
            expected = brute_force_dp(stops, total, capacity)
            if expected is None:
                with self.assertRaises(InfeasibleRouteError):
                    optimal_plan(stops, total, capacity, 1)
                continue
            plan = optimal_plan(stops, total, capacity, 1)
            self.assertAlmostEqual(plan.total_cost, expected, places=6)
            self.assertAlmostEqual(plan.total_gallons, total, places=6)
            checked += 1
        self.assertGreater(checked, 500)

    def test_never_worse_than_naive(self):
        rng = random.Random(7)
        for _ in range(500):
            total = rng.randint(100, 3000)
            miles = sorted({0} | {rng.uniform(0, total) for _ in range(rng.randint(10, 80))})
            stops = [Stop(m, rng.uniform(2.7, 6.4)) for m in miles]
            try:
                best = optimal_plan(stops, total, 500, 10)
                naive = naive_plan(stops, total, 500, 10)
            except InfeasibleRouteError:
                continue
            self.assertLessEqual(best.total_cost, naive.total_cost + 1e-6)
            self.assertAlmostEqual(naive.total_gallons, total / 10, places=6)


class ConsolidateTests(SimpleTestCase):
    def test_tiny_top_up_is_folded_into_previous_stop(self):
        from routing.services.optimizer import consolidate
        stops = [Stop(0, 3.00), Stop(300, 2.99), Stop(320, 2.98)]
        exact = optimal_plan(stops, total_miles=700, max_range=500, mpg=10)
        practical = consolidate(exact, capacity=50, min_gallons=10)
        self.assertLess(len(practical.purchases), len(exact.purchases))
        self.assertAlmostEqual(practical.total_gallons, exact.total_gallons)
        self.assertLess(practical.total_cost - exact.total_cost, 0.5)

    def test_never_overfills_the_tank(self):
        from routing.services.optimizer import consolidate
        rng = random.Random(3)
        for _ in range(500):
            total = rng.randint(100, 3000)
            miles = sorted({0} | {rng.uniform(0, total) for _ in range(rng.randint(10, 80))})
            stops = [Stop(m, rng.uniform(2.7, 6.4)) for m in miles]
            try:
                plan = consolidate(optimal_plan(stops, total, 500, 10), 50, 10)
            except InfeasibleRouteError:
                continue
            for p in plan.purchases:
                self.assertLessEqual(p.fuel_on_arrival + p.gallons, 50 + 1e-6)
            self.assertAlmostEqual(plan.total_gallons, total / 10, places=6)

    def test_consolidated_plan_is_always_drivable(self):
        """Replay the plan mile by mile: fuel never < 0 and never > tank."""
        from routing.services.optimizer import consolidate
        rng = random.Random(11)
        for _ in range(800):
            total = rng.randint(100, 3000)
            miles = sorted({0} | {rng.uniform(0, total) for _ in range(rng.randint(10, 80))})
            stops = [Stop(m, rng.uniform(2.7, 6.4)) for m in miles]
            try:
                plan = consolidate(optimal_plan(stops, total, 500, 10), 50, 10)
            except InfeasibleRouteError:
                continue
            fuel, pos = 0.0, 0.0
            for p in plan.purchases:
                fuel -= (p.stop.mile - pos) / 10
                pos = p.stop.mile
                self.assertGreaterEqual(fuel, -1e-6)
                fuel += p.gallons
                self.assertLessEqual(fuel, 50 + 1e-6)
            fuel -= (total - pos) / 10
            self.assertAlmostEqual(fuel, 0, places=6)
