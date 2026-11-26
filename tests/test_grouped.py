"""Independent probability checks and boundary records for the two new games."""
import copy
import itertools
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from endfield_luck.errors import ExactLimitError, ImpossibleRecord, InputError
from endfield_luck.grouped import Request, analyze_grouped, catalog, profiles, template, validate
from webapp.server import analyze_payload


def make_input(profile="ba-cn-pickup-3pct", draws=0, records=(), pity=0, weights=None):
    data = template(profiles()[profile])
    data["draws"] = draws
    data["initial"]["pity"] = pity
    data["observed"]["records"] = [{"pull": pull, "category": category} for pull, category in records]
    if weights is not None:
        data["weights"] = weights
    return data


def pmf(result, metric):
    return dict(result["metrics"][metric]["distribution"]["points"])


class GroupedProbabilityTests(unittest.TestCase):
    def test_ba_marginals_equal_independent_binomial_laws(self):
        n = 40
        result = analyze_grouped(make_input(draws=n, records=[(4, "up"), (30, "off")]))
        for metric, probability in (("six_star_total", .03), ("up", .007), ("off", .023)):
            expected = [math.comb(n, k) * probability ** k * (1 - probability) ** (n - k) for k in range(n + 1)]
            actual = pmf(result, metric)
            for k, probability_mass in enumerate(expected):
                self.assertTrue(math.isclose(actual.get(k, 0), probability_mass, rel_tol=2e-13, abs_tol=1e-15),
                                f"{metric}, k={k}: {actual.get(k, 0)} != {probability_mass}")
            self.assertAlmostEqual(result["metrics"][metric]["expected"], n * probability, places=12)
        self.assertEqual(result["metric_labels"]["six_star_total"], "3星总出货")

    def test_weighted_joint_law_by_exhaustive_independent_trials(self):
        data = make_input(draws=4, weights={"up": "0.3", "off": "4"})
        result = analyze_grouped(data)
        expected = {}
        outcomes = [(0, .97), (3, .007), (40, .023)]
        for sequence in itertools.product(outcomes, repeat=4):
            score = sum(item[0] for item in sequence)
            expected[score] = expected.get(score, 0) + math.prod(item[1] for item in sequence)
        self.assertEqual(set(pmf(result, "weighted")), set(expected))
        for score, probability in expected.items():
            self.assertAlmostEqual(pmf(result, "weighted")[score], probability, places=14)
        self.assertEqual(result["metrics"]["weighted"]["unit"], "0.1")
        self.assertEqual(result["metrics"]["weighted"]["rank"]["midrank"], .5 * expected[0])

    def test_arknights_50_51_98_99_pity_boundaries(self):
        profile = profiles()["ak-cn-legacy-50"]
        for pity, probability in ((0, .02), (49, .02), (50, .04), (97, .98), (98, 1)):
            self.assertAlmostEqual(profile.probability(pity), probability)
        for profile_id in ("ak-cn-legacy-50", "ak-cn-single-150", "ak-cn-standard-selection"):
            result = analyze_grouped(make_input(profile_id, 2, [(1, "off")], pity=98))
            self.assertAlmostEqual(result["metrics"]["six_star_total"]["expected"], 1.02)
            self.assertAlmostEqual(result["metrics"]["up"]["expected"], .51)
            self.assertAlmostEqual(pmf(result, "six_star_total")[1], .98)
            self.assertAlmostEqual(pmf(result, "six_star_total")[2], .02)

    def test_arknights_total_matches_independent_renewal_recurrence(self):
        # This reference tracks only rarity pity and count, with no UP adapter.
        reference = {(0, 0): 1.0}
        for _ in range(120):
            following = {}
            for (failures, count), mass in reference.items():
                p = min(1.0, .02 + max(0, failures - 49) * .02)
                following[(0, count + 1)] = following.get((0, count + 1), 0) + mass * p
                if p < 1:
                    key = (failures + 1, count)
                    following[key] = following.get(key, 0) + mass * (1 - p)
            reference = following
        expected = {}
        for (_, count), probability in reference.items():
            expected[count] = expected.get(count, 0) + probability
        result = analyze_grouped(make_input("ak-cn-limited-70", 120, [(50, "up"), (100, "off")]))
        for count, probability in expected.items():
            self.assertAlmostEqual(pmf(result, "six_star_total").get(count, 0), probability, places=12)

    def test_fixed_sample_simulation_reproduces_and_agrees_with_exact(self):
        data = make_input("ak-cn-single-150", 180, [(50, "up"), (100, "off"), (150, "off")])
        exact = analyze_grouped(data)
        first = analyze_grouped(data, method="simulate", samples=40000, seed=7)
        second = analyze_grouped(data, method="simulate", samples=40000, seed=7)
        self.assertEqual(first["metrics"], second["metrics"])
        for metric in exact["metrics"]:
            self.assertAlmostEqual(exact["metrics"][metric]["expected"], first["metrics"][metric]["expected"], delta=.06)
            self.assertAlmostEqual(exact["metrics"][metric]["rank"]["midrank"], first["metrics"][metric]["rank"]["midrank"], delta=.012)
        self.assertIn("Hoeffding", first["markdown"])

    def test_zero_draws_and_zero_weight_one_category(self):
        for profile in profiles():
            result = analyze_grouped(make_input(profile))
            for metric in result["metrics"].values():
                self.assertEqual(metric["rank"]["midrank"], .5)
                self.assertEqual(metric["distribution"]["mass"], 1)
                self.assertFalse(metric["informative"])
        result = analyze_grouped(make_input(draws=30, weights={"up": "1", "off": "0"}))
        self.assertEqual(result["metrics"]["weighted"], result["metrics"]["up"])

    def test_no_conditioning_on_actual_final_pity(self):
        first = analyze_grouped(make_input(draws=40))
        second = analyze_grouped(make_input(draws=40, records=[(40, "up")]))
        for metric in first["metrics"]:
            self.assertEqual(first["metrics"][metric]["distribution"], second["metrics"][metric]["distribution"])


class GroupedRecordTests(unittest.TestCase):
    def checked(self, profile, draws, records, **kwargs):
        return validate(Request.parse(make_input(profile, draws, records, **kwargs)))

    def test_single_up_150th_not_forced_151st_six_star_is(self):
        prior = [(50, "off"), (100, "off"), (150, "off")]
        self.checked("ak-cn-single-150", 150, prior)
        self.assertTrue(self.checked("ak-cn-single-150", 151, prior + [(151, "up")])["selection_used"])
        with self.assertRaises(ImpossibleRecord):
            self.checked("ak-cn-single-150", 151, prior + [(151, "off")])
        # The guarantee affects the next six-star, not rarity probability on draw 151.
        self.checked("ak-cn-single-150", 180, prior)

    def test_early_up_restarts_drought_without_consuming_selection(self):
        prior = [(1, "up"), (50, "off"), (100, "off"), (150, "off"), (151, "off")]
        self.assertFalse(self.checked("ak-cn-single-150", 151, prior)["selection_used"])
        with self.assertRaises(ImpossibleRecord):
            self.checked("ak-cn-single-150", 152, prior + [(152, "off")])
        self.assertTrue(self.checked("ak-cn-single-150", 152, prior + [(152, "up")])["selection_used"])

    def test_single_up_selection_does_not_repeat_after_consumed(self):
        records = [(50, "off"), (100, "off"), (150, "off"), (151, "up"),
                   (200, "off"), (250, "off"), (300, "off"), (302, "off")]
        self.assertTrue(self.checked("ak-cn-single-150", 302, records)["selection_used"])

    def test_double_up_milestones_and_no_third_guarantee(self):
        for profile in ("ak-cn-standard-selection", "ak-cn-kernel-selection"):
            records = [(50, "up"), (100, "off"), (150, "off"), (151, "up"),
                       (200, "off"), (250, "off"), (300, "off"), (301, "up"),
                       (350, "off"), (400, "off"), (401, "off")]
            self.assertEqual(self.checked(profile, 401, records)["selection_mask"], 3)
            for position in (151, 301):
                broken = [(p, "off" if p == position else c) for p, c in records]
                with self.assertRaises(ImpossibleRecord):
                    self.checked(profile, 401, broken)

    def test_impossible_rarity_gap_rejected(self):
        with self.assertRaises(ImpossibleRecord):
            self.checked("ak-cn-legacy-50", 99, [])
        with self.assertRaises(ImpossibleRecord):
            self.checked("ak-cn-legacy-50", 1, [], pity=98)

    def test_inherited_pity_and_region_template_validation(self):
        for profile in ("ba-cn-pickup-3pct", "ak-cn-limited-70"):
            with self.assertRaises(InputError):
                Request.parse(make_input(profile, pity=1))
        for change in ({"schema_version": 2.0}, {"profile_id": []}, {"game_id": "endfield"},
                       {"draws": True}, {"draws": 2001}, {"initial": {"pity": -1}},
                       {"weights": {"up": 0, "off": 0}}):
            data = make_input(); data.update(change)
            with self.assertRaises(InputError):
                Request.parse(data)

    def test_invalid_record_details_rejected(self):
        for records in ([{"pull": 1, "category": "up"}] * 2,
                        [{"pull": 1, "category": "UP"}], [{"pull": 0, "category": "up"}],
                        [{"pull": 4, "category": "off"}], [{"pull": 1, "category": "up", "gift": True}]):
            data = make_input(draws=3); data["observed"]["records"] = records
            with self.assertRaises(InputError):
                Request.parse(data)

    def test_budget_and_precision_fail_without_partial_report(self):
        with self.assertRaises(ExactLimitError):
            analyze_grouped(make_input(draws=5), max_cells=1)
        with self.assertRaises(InputError):
            analyze_grouped(make_input(draws=5, weights={"up": "1", "off": "0.00000000000000000001"}), method="simulate")
        with self.assertRaises(InputError):
            analyze_grouped(make_input(), method="simulate", samples=True)

    def test_catalog_and_api_dispatch_preserve_game_and_sources(self):
        for game in ("blue_archive", "arknights"):
            payload = catalog(game)
            for data in payload["templates"].values():
                original = copy.deepcopy(data)
                result = analyze_payload({"input": data})
                self.assertEqual(result["game_id"], game)
                self.assertEqual(result["input_snapshot"], original)
                self.assertEqual(data, original)
                self.assertTrue(result["source_urls"])
                json.dumps(result, allow_nan=False)
        with self.assertRaises(ValueError):
            analyze_payload({"input": {"game_id": "unknown"}})


if __name__ == "__main__":
    unittest.main()
