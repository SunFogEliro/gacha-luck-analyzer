from copy import deepcopy
from fractions import Fraction as F
import json
import unittest

import numpy as np

from tests.helpers import ROOT, RULES, example, request, scope
from endfield_luck.application import analyze
from endfield_luck.errors import AnalysisCancelled, ExactLimitError
from endfield_luck.exact import ExactOptions


class ExactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.small = analyze(request(), RULES)
        data = example()
        data["initial"]["pity"]["chartered"] = 0
        data["plan"][0]["count"] = 240
        data["weights"] = {"A": 1, "B": 0, "C": 0, "D": 0}
        data["observed"] = {"mode": "counts", "segments": [{"counts": {"A": 3}}]}
        cls.large = analyze(request(data), RULES)
        cls.reference = json.loads((ROOT / "docs/phase-1/数值验证结果.json").read_text(encoding="utf-8"))

    def test_individual_weight_goldens(self):
        metric = self.small["metrics"]["weighted"]
        self.assertEqual(metric["actual"], "5")
        self.assertEqual(metric["unit"], "0.1")
        self.assertAlmostEqual(metric["expected"], 3.7464, places=13)
        for field, expected in [("lower", F(2237, 4500)), ("tied", F(62, 125)),
                                ("higher", F(31, 4500)), ("midrank", F(3353, 4500))]:
            self.assertAlmostEqual(metric["rank"][field], float(expected), places=14)

    def test_individual_non_up_identity_changes_rank(self):
        for character, expected in [("B", F(1117, 4500)), ("C", F(31, 375)), ("D", F(207, 500))]:
            data = example()
            data["observed"]["segments"][0]["counts"] = {character: 1}
            result = analyze(request(data), RULES)
            self.assertAlmostEqual(result["metrics"]["weighted"]["rank"]["midrank"], float(expected), places=14)

    def test_two_class_presets_reproduce_reference(self):
        for up, off, expected in [(1, 1, .496), (2, 1, .745), (3, 1, .746), (5, 1, .746), (1, 0, .748)]:
            data = example()
            data["weights"] = {"A": up, "B": off, "C": off, "D": off}
            result = analyze(request(data), RULES)
            self.assertAlmostEqual(result["metrics"]["weighted"]["rank"]["midrank"], expected, places=14)

    def test_decimal_scale_changes_score_but_not_rank(self):
        data = example()
        data["weights"] = {"A": "50", "B": "30", "C": "3", "D": "40"}
        scaled = analyze(request(data), RULES)
        self.assertEqual(scaled["metrics"]["weighted"]["actual"], "50")
        self.assertEqual(scaled["metrics"]["weighted"]["rank"], self.small["metrics"]["weighted"]["rank"])
        self.assertNotEqual(scaled["input_sha256"], self.small["input_sha256"])
        self.assertEqual(scaled["rule_sha256"], self.small["rule_sha256"])

    def test_score_distribution_matches_all_direct_two_draw_paths(self):
        identity = {"A": F(1, 2), "B": F(1, 6), "C": F(1, 6), "D": F(1, 6)}
        weights = {"A": 50, "B": 30, "C": 3, "D": 40}
        expected = {}
        for first, first_probability in identity.items():
            score = weights[first]
            expected[score] = expected.get(score, F(0)) + first_probability * F(124, 125)
            for second, second_probability in identity.items():
                total = score + weights[second]
                expected[total] = expected.get(total, F(0)) + first_probability * F(1, 125) * second_probability
        points = dict(self.small["metrics"]["weighted"]["distribution"]["points"])
        self.assertEqual(set(points), set(expected))
        for score, probability in expected.items():
            self.assertAlmostEqual(points[score], float(probability), places=15)

    def test_240_expectations_against_frozen_rational_reference(self):
        expected = self.reference["normal_count_expectations"]["240"]
        for name in ("up", "off"):
            self.assertAlmostEqual(self.large["metrics"][name]["expected"], float(expected[name]["decimal"]), places=12)
        token = [reward for reward in self.large["rewards"] if reward["kind"] == "up_token"]
        self.assertEqual(sum(reward["amount"] for reward in token), 1)
        self.assertEqual(self.large["metrics"]["up"]["actual"], "3")

    def test_first_up_against_frozen_reference(self):
        first = self.large["normal_first_up"]
        self.assertTrue(first["certain_within_plan"])
        self.assertEqual(first["right_censored_probability"], 0)
        self.assertAlmostEqual(first["expected_normal_draws"], float(self.reference["first_normal_up_expected_draws"]["decimal"]), places=12)
        self.assertAlmostEqual(first["pmf"][119]["probability"], float(self.reference["probability_first_normal_up_exactly_120"]["decimal"]), places=13)
        cumulative = 0.0
        for entry in first["pmf"]:
            cumulative += entry["probability"]
            draw = str(entry["normal_draw"])
            if draw in self.reference["first_normal_up_cdf"]:
                self.assertAlmostEqual(cumulative, float(self.reference["first_normal_up_cdf"][draw]["decimal"]), places=13)

    def test_probability_mass_and_numerical_resolution(self):
        for result in [self.small, self.large]:
            for metric in result["metrics"].values():
                distribution = metric["distribution"]
                self.assertLessEqual(distribution["mass_residual"], distribution["arithmetic_error_bound"])
                self.assertAlmostEqual(sum(row[1] for row in distribution["points"]), 1, places=12)
                self.assertIsNone(distribution["statistical_confidence_interval"])
        self.assertGreater(self.large["metrics"]["up"]["distribution"]["underflowed_reachable_scores"], 0)

    def test_final_state_validation_does_not_condition_population(self):
        data = example()
        data["initial"]["pity"]["chartered"] = 0
        data["observed"]["segments"][0]["counts"] = {"A": 1}
        plain = analyze(request(data), RULES)
        data["observed"]["final_state"] = {"pity": {"chartered": 0}}
        checked = analyze(request(data), RULES)
        self.assertEqual(plain["metrics"], checked["metrics"])
        self.assertGreater(plain["record_validation"]["possible_final_states"], checked["record_validation"]["possible_final_states"])

    def test_expedited_moments_add_without_consuming_normal_guarantee(self):
        result = analyze(request(example("chartered-expedited-120")), RULES, include_points=False)
        expected = self.reference["normal_count_expectations"]["120"]
        self.assertAlmostEqual(result["metrics"]["up"]["expected"], float(expected["up"]["decimal"]) + .04, places=12)
        self.assertAlmostEqual(result["metrics"]["off"]["expected"], float(expected["off"]["decimal"]) + .04, places=12)
        self.assertAlmostEqual(result["normal_first_up"]["expected_normal_draws"], 81.37567692616724, places=12)

    def test_zero_weight_up_still_consumes_120(self):
        data = example()
        data["initial"]["scopes"]["chartered:demo-abcd"] = scope(119)
        data["plan"][0]["count"] = 1
        data["weights"] = {"A": 0, "B": 1, "C": 1, "D": 1}
        result = analyze(request(data), RULES)
        self.assertEqual(result["metrics"]["weighted"]["actual"], "0")
        self.assertFalse(result["metrics"]["weighted"]["informative"])
        self.assertEqual(result["metrics"]["weighted"]["rank"]["midrank"], .5)
        self.assertFalse(result["record_validation"]["final_state"]["guarantee_pending"]["chartered:demo-abcd"])

    def test_basic_total_only_matches_six_star_expectation(self):
        result = analyze(request(example("standard-80")), RULES)
        self.assertEqual(set(result["metrics"]), {"six_star_total"})
        self.assertIsNone(result["normal_first_up"])
        self.assertAlmostEqual(result["metrics"]["six_star_total"]["expected"],
                               2 * float(self.reference["normal_count_expectations"]["80"]["up"]["decimal"]), places=12)
        self.assertTrue(result["metrics"]["six_star_total"]["rank"]["lower_structurally_zero"])

    def test_zero_draw_degenerate_distribution(self):
        data = example()
        data["plan"][0]["count"] = 0
        data["observed"]["segments"][0]["counts"] = {}
        result = analyze(request(data), RULES)
        self.assertEqual(result["metrics"]["weighted"]["distribution"]["points"], [[0, 1.0]])
        self.assertEqual(result["metrics"]["weighted"]["rank"]["midrank"], .5)

    def test_exact_resource_and_cancel_fail_explicitly(self):
        with self.assertRaises(ExactLimitError):
            analyze(request(), RULES, options=ExactOptions(max_cells=1))
        with self.assertRaises(ExactLimitError):
            analyze(request(), RULES, options=ExactOptions(max_states=1))
        with self.assertRaises(ExactLimitError):
            analyze(request(), RULES, options=ExactOptions(max_seconds=1e-12))
        with self.assertRaises(AnalysisCancelled):
            analyze(request(), RULES, cancelled=lambda: True)


if __name__ == "__main__":
    unittest.main()
