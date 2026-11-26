"""Stage 1 mathematical reference checks; not the production gacha engine.

Uses exact fractions, small enumerations, and two independent renewal formulas.
Run with: python research/verify_phase1_math.py
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction
from math import factorial, gcd, lcm
from pathlib import Path
import unittest


F = Fraction
ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "data/rules/endfield/user-confirmed-cn-2026-11-25-r1.json"


def hazard(k: int) -> Fraction:
    if not 1 <= k <= 80:
        raise ValueError("six-star draw index must be in 1..80")
    if k == 80:
        return F(1)
    return F(1, 125) if k <= 65 else F(8 + 50 * (k - 65), 1000)


def decimal_value(value: Fraction) -> str:
    with localcontext() as ctx:
        ctx.prec = 26
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def record(value: Fraction) -> dict[str, str]:
    return {"exact": str(value), "decimal": decimal_value(value)}


def weights_as_integers(values: list[str]) -> list[int]:
    numbers = [Decimal(value) for value in values]
    if any(not value.is_finite() or value < 0 for value in numbers):
        raise ValueError("weights must be finite and nonnegative")
    fractions = [F(value) for value in numbers]
    if not any(fractions):
        raise ValueError("at least one weight must be positive")
    denominator = lcm(*(value.denominator for value in fractions))
    integers = [value.numerator * (denominator // value.denominator) for value in fractions]
    divisor = gcd(*integers)
    return [value // divisor for value in integers]


def branches(pity: int, pending: bool, progress: int | None):
    """Small scalar reference with no rewards or banner migration."""
    if not 0 <= pity < 80:
        raise ValueError("invalid six-star pity")
    if pending and (progress is None or not 0 <= progress < 120):
        raise ValueError("invalid pending guarantee progress")
    if not pending and progress is not None:
        raise ValueError("fulfilled guarantee has no active counter")
    if pending and progress == 119:
        return [(0, False, None, 1, 0, F(1))]
    chance = hazard(pity + 1)
    next_progress = progress + 1 if pending else None
    candidates = [
        (pity + 1, pending, next_progress, 0, 0, 1 - chance),
        (0, False, None, 1, 0, chance / 2),
        (0, pending, next_progress, 0, 1, chance / 2),
    ]
    return [row for row in candidates if row[-1]]


def small_count_law(n: int, pity: int = 0, pending: bool = True, progress: int | None = 0):
    distribution = {(pity, pending, progress, 0, 0): F(1)}
    for _ in range(n):
        following = defaultdict(F)
        for (p, active, c, up, off), mass in distribution.items():
            for np, na, nc, du, do, probability in branches(p, active, c):
                following[np, na, nc, up + du, off + do] += mass * probability
        distribution = dict(following)
    marginal = defaultdict(F)
    for (_, _, _, up, off), mass in distribution.items():
        marginal[up, off] += mass
    return dict(marginal)


def first_six_law(initial_pity: int = 0):
    survival = F(1)
    law = {}
    for step in range(1, 81 - initial_pity):
        probability = hazard(initial_pity + step)
        law[step] = survival * probability
        survival *= 1 - probability
    return law


def first_up_absorbing(initial_pity: int = 0, progress: int = 0):
    """Survival-state DP, before the first ordinary UP only."""
    states = {initial_pity: F(1)}
    law = {}
    survival = {0: F(1)}
    for step in range(1, 121 - progress):
        following = defaultdict(F)
        hit = F(0)
        for pity, mass in states.items():
            if progress + step == 120:
                hit += mass
                continue
            chance = hazard(pity + 1)
            hit += mass * chance / 2
            following[0] += mass * chance / 2
            if chance < 1:
                following[pity + 1] += mass * (1 - chance)
        states = dict(following)
        law[step] = hit
        survival[step] = sum(states.values(), F(0))
    return law, survival


def renewal_no_up(max_steps: int):
    """Independent convolution over intervals between six stars; no 120 cap."""
    first = first_six_law()
    survival_six = [F(1)]
    for step in range(1, max_steps + 1):
        survival_six.append(survival_six[-1] - first.get(step, F(0)))
    no_up = [F(1)]
    for step in range(1, max_steps + 1):
        no_up.append(
            survival_six[step]
            + sum((probability * no_up[step - k] / 2
                   for k, probability in first.items() if k <= step), F(0))
        )
    return no_up


def ordinary_moments(max_steps: int = 240, pending: bool = True):
    """Mass plus count moments; keeps no joint count histogram."""
    states = {(0, pending, 0 if pending else None): (F(1), F(0), F(0))}
    result = {}
    for step in range(1, max_steps + 1):
        following = defaultdict(lambda: [F(0), F(0), F(0)])
        for (p, active, c), (mass, up, off) in states.items():
            for np, na, nc, du, do, probability in branches(p, active, c):
                target = following[np, na, nc]
                target[0] += mass * probability
                target[1] += (up + mass * du) * probability
                target[2] += (off + mass * do) * probability
        states = {key: tuple(value) for key, value in following.items()}
        result[step] = tuple(sum((value[i] for value in states.values()), F(0)) for i in range(3))
    return result


def renewal_six_expectation(max_steps: int):
    first = first_six_law()
    means = [F(0)]
    for step in range(1, max_steps + 1):
        means.append(sum((probability * (1 + means[step - k])
                          for k, probability in first.items() if k <= step), F(0)))
    return means


def score_rank(distribution, weights, actual):
    target_score = sum(w * count for w, count in zip(weights, actual))
    lower = tie = higher = F(0)
    for counts, probability in distribution.items():
        score = sum(w * count for w, count in zip(weights, counts))
        if score < target_score:
            lower += probability
        elif score == target_score:
            tie += probability
        else:
            higher += probability
    return lower, tie, higher, lower + tie / 2


def four_character_example():
    """Two ordinary pulls from pity 79; no 120 threshold in this example."""
    probabilities = [F(1, 2), F(1, 6), F(1, 6), F(1, 6)]
    distribution = defaultdict(F)
    for i, probability in enumerate(probabilities):
        single = tuple(int(index == i) for index in range(4))
        distribution[single] += probability * F(124, 125)
        for j, next_probability in enumerate(probabilities):
            pair = tuple(int(index == i) + int(index == j) for index in range(4))
            distribution[pair] += probability * F(1, 125) * next_probability
    return dict(distribution)


def polynomial_product(left, right):
    product = defaultdict(F)
    for a, probability_a in left.items():
        for b, probability_b in right.items():
            product[a + b] += probability_a * probability_b
    return dict(product)


def conditional_score_law(count_law, up_weight, off_weights):
    """Independent identity mixture conditioned on exact UP/off counts."""
    off_identity = defaultdict(F)
    for weight in off_weights:
        off_identity[weight] += F(1, len(off_weights))
    powers = [{0: F(1)}]
    for _ in range(max(off for _, off in count_law)):
        powers.append(polynomial_product(powers[-1], off_identity))
    result = defaultdict(F)
    for (up, off), mass in count_law.items():
        for subtotal, conditional_probability in powers[off].items():
            result[up * up_weight + subtotal] += mass * conditional_probability
    return dict(result)


def cumulative_rewards(start: int, steps: int, pool: str):
    thresholds = (30,) if pool == "chartered" else (30, 60, 90)
    expedited = 10 * sum(start < point <= start + steps for point in thresholds)
    tokens = (start + steps) // 240 - start // 240
    books = int(start < 60 <= start + steps) if pool == "chartered" else 0
    return expedited, books, tokens


class MathematicalChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first_up, cls.survival = first_up_absorbing()
        cls.renewal = renewal_no_up(119)
        cls.moments = ordinary_moments()

    def test_snapshot_matches_reference(self):
        snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        six = snapshot["common_normal_six_star"]
        self.assertEqual(F(six["base_probability"]), F(1, 125))
        self.assertEqual(six["soft_pity_after_failures"], 65)
        self.assertEqual(F(six["soft_pity_increment"]), F(1, 20))
        self.assertEqual(six["hard_pity_pull"], 80)
        self.assertEqual(F(snapshot["single_up_distribution"]["up_conditional_probability"]), F(1, 2))
        self.assertTrue(snapshot["first_up_guarantee"]["one_time"])
        self.assertFalse(snapshot["first_up_guarantee"]["expedited_up_fulfills"])
        self.assertFalse(snapshot["evaluation"]["include_deterministic_rewards_in_random_score"])
        charter = snapshot["pool_types"]["chartered"]
        reconstruction = snapshot["pool_types"]["reconstruction"]
        self.assertEqual(charter["six_star_pity_scope"], "chartered_all")
        self.assertEqual(charter["up_guarantee_scope"], "banner_instance")
        self.assertEqual(reconstruction["six_star_pity_scope"], "reconstruction_all")
        self.assertEqual(reconstruction["up_guarantee_scope"], "character_rerun_family")

    def test_hazard_boundaries(self):
        self.assertEqual([hazard(k) for k in [64, 65, 66, 79, 80]],
                         [F(1, 125), F(1, 125), F(29, 500), F(177, 250), F(1)])
        self.assertTrue(all(0 <= hazard(k) <= 1 for k in range(1, 81)))

    def test_single_step_normalization(self):
        for pity in range(80):
            for active, count in [(False, None), (True, 0), (True, 118), (True, 119)]:
                options = branches(pity, active, count)
                self.assertEqual(sum(row[-1] for row in options), 1)
                self.assertTrue(all(0 <= row[-1] <= 1 and 0 <= row[0] < 80 for row in options))

    def test_120_has_priority_for_every_pity(self):
        for pity in range(80):
            self.assertEqual(branches(pity, True, 119), [(0, False, None, 1, 0, F(1))])

    def test_fulfilled_120_does_not_restart(self):
        ordinary = branches(0, False, None)
        self.assertEqual(sum(row[-1] for row in ordinary if row[3]), F(1, 250))
        self.assertTrue(any(row[4] == 1 for row in ordinary))
        self.assertEqual(branches(79, False, None),
                         [(0, False, None, 1, 0, F(1, 2)), (0, False, None, 0, 1, F(1, 2))])

    def test_off_six_resets_only_six_pity(self):
        off = next(row for row in branches(79, True, 44) if row[4])
        self.assertEqual(off[:5], (0, True, 45, 0, 1))

    def test_small_law_matches_independent_multinomial(self):
        steps = 4
        law = small_count_law(steps)
        for up in range(steps + 1):
            for off in range(steps + 1 - up):
                low = steps - up - off
                coefficient = factorial(steps) // (factorial(up) * factorial(off) * factorial(low))
                expected = coefficient * F(1, 250) ** (up + off) * F(124, 125) ** low
                self.assertEqual(law[up, off], expected)
        self.assertEqual(sum(law.values()), 1)

    def test_two_pull_pity_law(self):
        self.assertEqual(small_count_law(2, 79), {
            (1, 0): F(62, 125), (0, 1): F(62, 125),
            (2, 0): F(1, 500), (1, 1): F(1, 250), (0, 2): F(1, 500)
        })

    def test_count_weight_rank_goldens(self):
        law = small_count_law(2, 79)
        gold = [F(62, 125), F(149, 200), F(373, 500), F(373, 500), F(187, 250)]
        for weights, expected in zip([(1, 1), (2, 1), (3, 1), (5, 1), (1, 0)], gold):
            self.assertEqual(score_rank(law, weights, (1, 0))[-1], expected)

    def test_individual_character_weights(self):
        law = four_character_example()
        weights = weights_as_integers(["5", "3", "0.3", "4"])
        self.assertEqual(weights, [50, 30, 3, 40])
        self.assertEqual(sum(law.values()), 1)
        low, tie, high, mid = score_rank(law, weights, (1, 0, 0, 0))
        self.assertEqual(low, F(2237, 4500))
        self.assertEqual(tie, F(62, 125))
        self.assertEqual(high, F(31, 4500))
        self.assertEqual(mid, F(3353, 4500))
        self.assertNotEqual(score_rank(law, weights, (0, 1, 0, 0))[-1],
                            score_rank(law, weights, (0, 0, 0, 1))[-1])
        collapsed = defaultdict(F)
        for (a, b, c, d), probability in law.items():
            collapsed[a, b + c + d] += probability
        self.assertEqual(dict(collapsed), small_count_law(2, 79))

    def test_conditional_identity_polynomial_matches_direct_paths(self):
        score_law = defaultdict(F)
        for counts, mass in four_character_example().items():
            score_law[sum(w * count for w, count in zip([50, 30, 3, 40], counts))] += mass
        self.assertEqual(conditional_score_law(small_count_law(2, 79), 50, [30, 3, 40]),
                         dict(score_law))
        self.assertEqual(sum(score_law.values()), 1)

    def test_weight_scaling_and_invalid_values(self):
        self.assertEqual(weights_as_integers(["5", "3", "0.3", "4"]),
                         weights_as_integers(["50", "30", "3", "40"]))
        self.assertEqual(weights_as_integers(["0.1", "0.2", "0.3"]), [1, 2, 3])
        self.assertEqual(weights_as_integers(["1", "0"]), [1, 0])
        for values in (["0", "0"], ["-1", "1"], ["NaN", "1"], ["Infinity", "0"]):
            with self.assertRaises(ValueError):
                weights_as_integers(values)

    def test_first_six_renewal(self):
        for pity in [0, 64, 65, 79]:
            law = first_six_law(pity)
            self.assertEqual(sum(law.values()), 1)
            self.assertLessEqual(max(law), 80 - pity)

    def test_first_up_matches_independent_renewal(self):
        for steps in range(120):
            self.assertEqual(self.survival[steps], self.renewal[steps])
        self.assertEqual(sum(self.first_up.values()), 1)
        self.assertEqual(self.survival[120], 0)
        self.assertEqual(self.first_up[120], self.renewal[119])
        self.assertEqual(sum(F(t) * p for t, p in self.first_up.items()),
                         sum(self.survival[t] for t in range(120)))

    def test_initial_progress_and_pity(self):
        for pity in [0, 65, 79]:
            law, survival = first_up_absorbing(pity, 119)
            self.assertEqual(law, {1: F(1)})
            self.assertEqual(survival[1], 0)
        law, _ = first_up_absorbing(79, 0)
        self.assertEqual(law[1], F(1, 2))

    def test_moments_conserve_mass(self):
        for step, (mass, up, off) in self.moments.items():
            self.assertEqual(mass, 1)
            self.assertTrue(0 <= up + off <= step)
            if step < 120:
                self.assertEqual(up, off)
            if step >= 120:
                self.assertGreaterEqual(up, 1)
                self.assertEqual(up - off, self.survival[119])

    def test_fulfilled_moments_match_independent_renewal(self):
        moments = ordinary_moments(100, False)
        expected_six = renewal_six_expectation(100)
        for step, (_, up, off) in moments.items():
            self.assertEqual(up, expected_six[step] / 2)
            self.assertEqual(off, expected_six[step] / 2)

    def test_milestones_do_not_repeat_or_count_expedited(self):
        self.assertEqual(cumulative_rewards(0, 30, "chartered"), (10, 0, 0))
        self.assertEqual(cumulative_rewards(30, 30, "chartered"), (0, 1, 0))
        self.assertEqual(cumulative_rewards(0, 90, "reconstruction"), (30, 0, 0))
        self.assertEqual(cumulative_rewards(90, 90, "reconstruction"), (0, 0, 0))
        self.assertEqual(cumulative_rewards(239, 1, "reconstruction"), (0, 0, 1))
        self.assertEqual(cumulative_rewards(479, 1, "chartered"), (0, 0, 1))
        self.assertEqual(cumulative_rewards(30, 0, "chartered"), (0, 0, 0))

    def test_expedited_probability_and_guarantee_independence(self):
        # Expedited draws never enter the absorbing normal-pull process.
        chance = F(1, 250)
        self.assertEqual(1 - (1 - chance) ** 10,
                         sum(F(factorial(10), factorial(k) * factorial(10 - k))
                             * chance ** k * (1 - chance) ** (10 - k) for k in range(1, 11)))
        self.assertEqual(self.survival[120], 0)
        self.assertGreater(self.survival[119] * (1 - chance) ** 10, 0)


def build_results(tests_run: int):
    first_six = first_six_law()
    first_up, survival = first_up_absorbing()
    moments = ordinary_moments()
    law = four_character_example()
    ranks = score_rank(law, [50, 30, 3, 40], (1, 0, 0, 0))
    return {
        "snapshot_id": "endfield-cn-user-20261125-r1",
        "stage": "phase_1_mathematical_reference",
        "method": "exact_rational_enumeration_and_independent_renewal_crosscheck",
        "tests_run": tests_run,
        "tests_passed": True,
        "normal_only_initial_state": {"six_star_pity": 0, "up_guarantee_pending": True, "normal_progress": 0},
        "first_six_expected_draws": record(sum(F(t) * p for t, p in first_six.items())),
        "first_normal_up_expected_draws": record(sum(F(t) * p for t, p in first_up.items())),
        "first_normal_up_cdf": {str(t): record(1 - survival[t]) for t in [1, 10, 30, 60, 65, 66, 79, 80, 119, 120]},
        "probability_first_normal_up_exactly_120": record(first_up[120]),
        "normal_count_expectations": {str(t): {"up": record(moments[t][1]), "off": record(moments[t][2])}
                                      for t in [30, 60, 80, 119, 120, 240]},
        "expedited_ten_at_least_one_up": record(1 - F(249, 250) ** 10),
        "normal_30_plus_expedited_10_at_least_one_up": record(1 - survival[30] * F(249, 250) ** 10),
        "two_normal_pulls_starting_pity_79": {
            "weights": {"A": "5", "B": "3", "C": "0.3", "D": "4"},
            "six_star_conditional_probabilities": {"A": "1/2", "B": "1/6", "C": "1/6", "D": "1/6"},
            "actual": {"A": 1, "B": 0, "C": 0, "D": 0},
            "lower": record(ranks[0]), "tied": record(ranks[1]), "higher": record(ranks[2]), "midrank": record(ranks[3]),
        },
        "limits": ["No production engine, GUI or timed Monte Carlo implementation in this verifier.",
                   "Reference values use the user-confirmed six-star model and the stated initial conditions.",
                   "Historical catalogs, live Wiki updates and celebration rules are separate work."],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write exact reference values after all checks pass.")
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MathematicalChecks)
    outcome = unittest.TextTestRunner(verbosity=2).run(suite)
    if not outcome.wasSuccessful():
        raise SystemExit(1)
    if args.output:
        output = args.output.resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(build_results(outcome.testsRun), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("Reference results saved:", output)


if __name__ == "__main__":
    main()
