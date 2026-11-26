from collections import Counter
from copy import deepcopy
import json
import math
import unittest

from tests.helpers import RULES, example, request, scope
from endfield_luck.application import analyze
from endfield_luck.errors import AnalysisCancelled, InputError
from endfield_luck.numeric import Weights
from endfield_luck.replay import replay_options
from endfield_luck.simulation import SimulationOptions, empirical_metric, simulate


class SimulationTests(unittest.TestCase):
    def test_saved_batches_reproduce_all_random_outputs(self):
        req = request(example("chartered-expedited-120"))
        first = simulate(req, RULES, options=SimulationOptions(seed=42, samples=8000))
        second = simulate(req, RULES, options=replay_options(first, req, RULES))
        for key in ["metrics", "characters", "normal_first_up", "rewards", "final_resources"]:
            self.assertEqual(first[key], second[key], key)
        self.assertEqual(sum(first["computation"]["batch_sizes"]), 8000)
        self.assertEqual(first["computation"]["stop_reason"], "sample_count")
        json.dumps(first, allow_nan=False)

    def test_simulation_matches_exact_across_mechanics(self):
        for name in ["individual-weights", "chartered-expedited-120", "reconstruction-inheritance", "standard-80"]:
            with self.subTest(name=name):
                req = request(example(name))
                exact = analyze(req, RULES)
                mc = simulate(req, RULES, options=SimulationOptions(seed=173, samples=100_000))
                for metric, expected in exact["metrics"].items():
                    estimate = mc["metrics"][metric]
                    lo, hi = estimate["rank"]["midrank_confidence_interval"]
                    self.assertLessEqual(lo, expected["rank"]["midrank"])
                    self.assertGreaterEqual(hi, expected["rank"]["midrank"])
                    self.assertAlmostEqual(estimate["expected"], expected["expected"], delta=.07)
                    probabilities = dict(expected["distribution"]["points"])
                    observed = dict(estimate["distribution"]["points"])
                    # A simultaneous conservative bound over this finite support.
                    epsilon = math.sqrt(math.log(2 * max(1, len(probabilities)) / 1e-6) / 200_000)
                    for score in set(probabilities) | set(observed):
                        self.assertLessEqual(abs(observed.get(score, 0) - probabilities.get(score, 0)), epsilon)

    def test_zero_weight_off_still_resets_pity(self):
        data = example()
        data["weights"] = {"A": 1, "B": 0, "C": 0, "D": 0}
        req = request(data)
        mc = simulate(req, RULES, options=SimulationOptions(seed=19, samples=100_000))
        exact = analyze(req, RULES)
        self.assertAlmostEqual(mc["metrics"]["up"]["expected"], exact["metrics"]["up"]["expected"], delta=.01)
        self.assertEqual(mc["metrics"]["up"]["distribution"]["points"], mc["metrics"]["weighted"]["distribution"]["points"])

    def test_guaranteed_up_and_no_repeated_120(self):
        data = example()
        data["initial"]["pity"]["chartered"] = 0
        data["initial"]["scopes"]["chartered:demo-abcd"] = scope(119)
        data["plan"][0]["count"] = 121
        data["observed"]["segments"][0]["counts"] = {"A": 1, "D": 1}
        result = simulate(request(data), RULES, options=SimulationOptions(seed=2, samples=20_000))
        first = result["normal_first_up"]
        self.assertEqual(first["pmf"], [{"normal_draw": 1, "probability": 1.0}])
        self.assertEqual(first["right_censored_probability"], 0)
        self.assertIn(1, dict(result["metrics"]["up"]["distribution"]["points"]))
        self.assertEqual([r["kind"] for r in result["rewards"]].count("up_token"), 1)

    def test_cancel_preserves_only_completed_players(self):
        snapshots = []
        stopped = [False]
        def progress(item):
            snapshots.append(item)
            stopped[0] = True
        class AdvancingClock:
            value = 0.0
            def __call__(self):
                self.value += .1
                return self.value
        result = simulate(request(), RULES, options=SimulationOptions(seed=1, samples=1000),
            progress=progress, cancelled=lambda: stopped[0], clock=AdvancingClock())
        self.assertEqual(result["computation"]["stop_reason"], "user_stopped")
        self.assertEqual(result["computation"]["samples"], snapshots[-1]["completed"])
        self.assertLess(result["computation"]["samples"], 1000)
        for metric in result["metrics"].values():
            self.assertEqual(sum(metric["rank"]["raw_counts"].values()), result["computation"]["samples"])

    def test_partial_first_batch_and_no_sample_are_not_reported(self):
        class Clock:
            calls = 0
            def __call__(self):
                self.calls += 1
                return 2 if self.calls >= 4 else 0
        with self.assertRaises(AnalysisCancelled):
            simulate(request(), RULES, options=SimulationOptions(seconds=1), clock=Clock())
        with self.assertRaises(AnalysisCancelled):
            simulate(request(), RULES, cancelled=lambda: True)

    def test_timed_budget_keeps_completed_batches(self):
        class Clock:
            calls = 0
            def __call__(self):
                self.calls += 1
                return self.calls * .01
        result = simulate(request(), RULES, options=SimulationOptions(seconds=.2, seed=1), clock=Clock())
        self.assertGreater(result["computation"]["samples"], 0)
        self.assertEqual(result["computation"]["stop_reason"], "time_limit")

    def test_zero_exceedance_has_positive_time_uniform_bound(self):
        rank = empirical_metric(Counter({0: 1000}), 1, 1000, .01)
        self.assertEqual(rank["higher"], 0)
        upper = rank["zero_higher_upper_bound"]
        self.assertGreater(upper, 0)
        self.assertAlmostEqual((1 - upper) ** 1000, 6 * .01 / (math.pi**2 * 1000**2), places=14)
        self.assertFalse(rank["higher_structurally_zero"])

    def test_ties_and_midrank_confidence_sequence(self):
        rank = empirical_metric(Counter({0: 50, 1: 40, 2: 10}), 1, 100, .01)
        self.assertEqual(rank["midrank"], .7)
        self.assertEqual(rank["raw_counts"], {"lower": 50, "tied": 40, "higher": 10})
        # For a Bernoulli truth p=.4, the total exact failure probability at
        # each look is bounded by alpha_n; summing looks proves early-stop use.
        from math import comb
        for n in [10, 40, 100]:
            failed = 0.0
            for k in range(n + 1):
                interval = empirical_metric(Counter({0: k, 2: n - k}), 1, n, .05)["midrank_confidence_interval"]
                if not interval[0] <= .4 <= interval[1]:
                    failed += comb(n, k) * .4**k * .6**(n-k)
            self.assertLessEqual(failed, 6 * .05 / (math.pi**2 * n**2))

    def test_invalid_options_and_replay_allocation_guard(self):
        for settings in [dict(seconds=0), dict(seconds=True), dict(seconds="1"), dict(seed=-1),
                         dict(seed=True), dict(samples=0), dict(alpha=float("nan")), dict(alpha=True),
                         dict(max_batch=0), dict(samples=4, replay_batches=(4,)),
                         dict(seed=1, samples=4, replay_batches=(5,)),
                         dict(seed=1, samples=4, replay_batches=(4,), max_batch=3)]:
            with self.subTest(settings=settings), self.assertRaises(InputError):
                SimulationOptions(**settings)
        result = simulate(request(), RULES, options=SimulationOptions(seed=1, samples=100))
        for path, value in [("input_sha256", "bad"), ("runtime", {"numpy": "wrong"}), ("computation", {})]:
            changed = deepcopy(result)
            changed[path] = value
            with self.assertRaises(InputError):
                replay_options(changed, request(), RULES)

    def test_extreme_decimal_weights_fail_cleanly(self):
        for value in ["1e1000", "1e-1000", "1e101"]:
            with self.subTest(value=value), self.assertRaises(InputError):
                Weights.from_mapping({"A": value}, ("A",))
        data = example()
        data["weights"]["A"] = "1e100"
        with self.assertRaisesRegex(InputError, "整数评分范围"):
            simulate(request(data), RULES)


if __name__ == "__main__":
    unittest.main()
