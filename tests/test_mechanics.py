import json
import unittest
from dataclasses import replace
from fractions import Fraction as F

from tests.helpers import RULES, ROOT, example, reconstruction, request, scope
from endfield_luck.domain import PoolType, Source
from endfield_luck.errors import ImpossibleRecord, InputError
from endfield_luck.plan import compile_plan
from endfield_luck.rules import apply_transition, event_transitions, transitions
from endfield_luck.validation import validate_observation


class MechanicsTests(unittest.TestCase):
    def test_hazard_all_boundaries(self):
        for pity, expected in [(0, F(1, 125)), (63, F(1, 125)), (64, F(1, 125)),
                               (65, F(29, 500)), (78, F(177, 250)), (79, F(1))]:
            self.assertEqual(RULES.hazard(pity), expected)

    def test_every_state_is_normalized_and_valid(self):
        banner = request().banners[0]
        for source in Source:
            for pity in range(80):
                for fulfilled, total in [(False, 0), (False, 119), (True, 240)]:
                    options = transitions(RULES, banner, source, pity, fulfilled, total)
                    self.assertEqual(sum(branch.probability for branch in options), 1)
                    self.assertTrue(all(branch.probability > 0 and 0 <= branch.next_pity < 80 for branch in options))

    def test_120_replaces_the_current_draw_for_any_pity(self):
        banner = request().banners[0]
        for pity in range(80):
            options = transitions(RULES, banner, Source.NORMAL, pity, False, 119)
            self.assertEqual(len(options), 1)
            branch = options[0]
            self.assertEqual((branch.character_id, branch.next_pity, branch.fulfilled, branch.trigger, branch.probability),
                             ("A", 0, True, "first_up_120", F(1)))

    def test_identity_half_on_base_soft_and_hard(self):
        banner = request().banners[0]
        for pity in [0, 65, 79]:
            options = transitions(RULES, banner, Source.NORMAL, pity, False, 80)
            six = sum(branch.probability for branch in options if branch.is_six_star)
            probabilities = {branch.character_id: branch.probability / six for branch in options if branch.is_six_star}
            self.assertEqual(probabilities, {"A": F(1, 2), "B": F(1, 6), "C": F(1, 6), "D": F(1, 6)})

    def test_non_up_resets_pity_and_preserves_guarantee(self):
        data = example()
        data["observed"] = {"mode": "full", "segments": [{"six_stars": [{"pull": 1, "character_id": "C"}]}]}
        data["weights"]["C"] = "0"
        req = request(data)
        plan = compile_plan(req, RULES)
        result = validate_observation(req, RULES, plan)
        self.assertEqual(result.final_states[0].pity[0], 1)
        self.assertFalse(result.final_states[0].fulfilled[0])

    def test_early_up_consumes_guarantee_permanently(self):
        req = request()
        first = transitions(RULES, req.banners[0], Source.NORMAL, 0, False, 0)
        up = next(branch for branch in first if branch.is_up)
        self.assertTrue(up.fulfilled)
        for total in [119, 120, 239, 359]:
            options = transitions(RULES, req.banners[0], Source.NORMAL, 0, up.fulfilled, total)
            self.assertTrue(any(branch.character_id is None for branch in options))
            self.assertEqual(sum(branch.probability for branch in options if branch.is_up), F(1, 250))

    def test_expedited_preserves_all_normal_state_even_up(self):
        banner = request().banners[0]
        for pity in [0, 65, 79]:
            for branch in transitions(RULES, banner, Source.EXPEDITED, pity, False, 119):
                self.assertEqual(branch.next_pity, pity)
                self.assertFalse(branch.fulfilled)
                self.assertEqual(branch.trigger, "none")

    def test_full_expedited_120_scenario(self):
        req = request(example("chartered-expedited-120"))
        plan = compile_plan(req, RULES)
        result = validate_observation(req, RULES, plan)
        self.assertTrue(result.final_states[0].fulfilled[0])
        self.assertEqual(result.final_states[0].pity[0], 0)
        self.assertEqual(plan.final_resources["scopes"]["chartered:demo-120"]["normal_count"], 120)
        self.assertEqual(plan.final_resources["scopes"]["chartered:demo-120"]["expedited_remaining"], 0)
        self.assertEqual([reward.kind for reward in plan.rewards], ["expedited_granted", "intelligence_book"])

    def test_reconstruction_family_119_survives_other_pool_and_expedited_up(self):
        req = request(example("reconstruction-inheritance"))
        plan = compile_plan(req, RULES)
        result = validate_observation(req, RULES, plan)
        pending = {key: not result.final_states[0].fulfilled[index] for index, key in enumerate(plan.guarantee_scopes)}
        self.assertEqual(pending, {"reconstruction:A-reruns": False, "reconstruction:B-reruns": True})
        self.assertEqual(plan.final_resources["scopes"]["reconstruction:A-reruns"]["normal_count"], 120)
        self.assertEqual(plan.final_resources["scopes"]["reconstruction:B-reruns"]["normal_count"], 1)

    def test_reconstruction_pity_shared_and_current_on_return(self):
        data = example("reconstruction-inheritance")
        data["initial"]["pity"]["reconstruction"] = 79
        data["initial"]["scopes"] = {"reconstruction:A-reruns": scope(10), "reconstruction:B-reruns": scope()}
        data["plan"] = [{"banner_id": key, "source": "normal", "count": 1}
                        for key in ["A-rerun-1", "B-rerun-1", "A-rerun-2"]]
        data["observed"] = {"mode": "full", "segments": [
            {"six_stars": [{"pull": 1, "character_id": "C", "trigger": "six_star_pity"}]},
            {"six_stars": []}, {"six_stars": []}]}
        req = request(data)
        plan = compile_plan(req, RULES)
        result = validate_observation(req, RULES, plan)
        self.assertEqual(result.final_states[0].pity[1], 2)
        self.assertEqual(plan.final_resources["scopes"]["reconstruction:A-reruns"]["normal_count"], 12)

    def test_chartered_pity_carries_but_120_is_new(self):
        data = example()
        old = data["banners"][0]
        new = dict(old, id="next", name="next")
        data["banners"].append(new)
        data["initial"]["pity"]["chartered"] = 78
        data["initial"]["scopes"]["chartered:demo-abcd"] = scope(118)
        data["initial"]["scopes"]["chartered:next"] = scope()
        data["plan"] = [{"banner_id": key, "source": "normal", "count": 1} for key in [old["id"], "next"]]
        data["observed"] = {"mode": "full", "segments": [{"six_stars": []},
            {"six_stars": [{"pull": 1, "character_id": "D", "trigger": "six_star_pity"}]}]}
        req = request(data)
        plan = compile_plan(req, RULES)
        final = validate_observation(req, RULES, plan).final_states[0]
        self.assertEqual(final.pity[0], 0)
        self.assertFalse(any(final.fulfilled))
        self.assertEqual(plan.events[1].normal_count_before, 0)

    def test_types_have_separate_pity(self):
        # Compile a type switch directly: the CLI requests separate analyses for standard scoring.
        data = example()
        data["banners"].append(reconstruction("rerun"))
        data["initial"]["pity"]["chartered"] = 79
        data["initial"]["pity"]["reconstruction"] = 0
        data["initial"]["scopes"]["reconstruction:A-reruns"] = scope()
        data["plan"] = [{"banner_id": "rerun", "source": "normal", "count": 1},
                        {"banner_id": "demo-abcd", "source": "normal", "count": 1}]
        data["observed"] = {"mode": "full", "segments": [{"six_stars": []},
            {"six_stars": [{"pull": 1, "character_id": "A", "trigger": "six_star_pity"}]}]}
        req = request(data)
        plan = compile_plan(req, RULES)
        final = validate_observation(req, RULES, plan).final_states[0]
        self.assertEqual(final.pity, (0, 1, 0))

    def test_240_token_is_inventory_not_pull(self):
        data = example()
        data["initial"]["pity"]["chartered"] = 0
        data["initial"]["scopes"]["chartered:demo-abcd"] = scope(239, False)
        data["plan"][0]["count"] = 1
        data["observed"] = {"mode": "full", "segments": [{"six_stars": []}]}
        req = request(data)
        plan = compile_plan(req, RULES)
        final = validate_observation(req, RULES, plan).final_states[0]
        self.assertEqual(len(plan.events), 1)
        self.assertEqual([(reward.kind, reward.amount) for reward in plan.rewards], [("up_token", 1)])
        self.assertEqual(final.pity[0], 1)

    def test_reconstruction_rewards_30_60_90_only_once(self):
        data = example("reconstruction-inheritance")
        data["initial"]["scopes"] = {"reconstruction:A-reruns": scope(29)}
        data["plan"] = [{"banner_id": "A-rerun-1", "source": "normal", "count": 61},
                        {"banner_id": "A-rerun-2", "source": "normal", "count": 1}]
        data["weights"] = {"A": 1, "C": 1}
        data["observed"] = {"mode": "counts", "segments": [{"counts": {"A": 1}}, {"counts": {}}]}
        plan = compile_plan(request(data), RULES)
        self.assertEqual(sum(reward.amount for reward in plan.rewards if reward.kind == "expedited_granted"), 30)
        self.assertEqual(plan.final_resources["scopes"]["reconstruction:A-reruns"]["expedited_remaining"], 30)

    def test_next_banner_book_conversion_and_ordinary_counting(self):
        data = example()
        data["banners"][0]["next_banner_id"] = "next"
        data["banners"].append(dict(data["banners"][0], id="next", next_banner_id=None))
        data["initial"]["scopes"]["chartered:demo-abcd"] = scope(59, False)
        data["initial"]["scopes"]["chartered:next"] = scope()
        data["initial"]["pity"]["chartered"] = 0
        data["plan"] = [{"banner_id": "demo-abcd", "source": "normal", "count": 1},
                        {"banner_id": "next", "source": "normal", "count": 10, "funding": "book_ticket"}]
        data["observed"] = {"mode": "full", "segments": [{"six_stars": []}, {"six_stars": []}]}
        req = request(data)
        plan = compile_plan(req, RULES)
        final = validate_observation(req, RULES, plan).final_states[0]
        self.assertEqual(final.pity[0], 11)
        self.assertEqual(plan.final_resources["tickets"]["next"], 0)
        self.assertFalse(plan.final_resources["scopes"]["chartered:demo-abcd"]["book_pending"])
        self.assertEqual(plan.final_resources["scopes"]["chartered:next"]["normal_count"], 10)

    def test_expedited_balance_and_ticket_balance_required(self):
        data = example()
        data["plan"][0]["source"] = "expedited"
        with self.assertRaises(InputError):
            compile_plan(request(data), RULES)
        data = example()
        data["plan"][0]["funding"] = "book_ticket"
        with self.assertRaises(InputError):
            compile_plan(request(data), RULES)

    def test_cannot_return_to_expired_chartered_banner(self):
        data = example()
        data["banners"].append(dict(data["banners"][0], id="next"))
        data["initial"]["scopes"]["chartered:next"] = scope()
        data["plan"] = [{"banner_id": key, "source": "normal", "count": 1} for key in ["demo-abcd", "next", "demo-abcd"]]
        data["observed"] = {"mode": "counts", "segments": [{"counts": {"A": 1}}, {"counts": {}}, {"counts": {}}]}
        with self.assertRaises(InputError):
            compile_plan(request(data), RULES)


if __name__ == "__main__":
    unittest.main()
