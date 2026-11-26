import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from endfield_luck.errors import ImpossibleRecord, InputError
from endfield_luck.grouped import analyze_grouped, profiles, template
from endfield_luck.weapon import _base_distribution, _next_state, analyze_weapon, template as weapon_template
from webapp.server import _catalog_payload, analyze_payload


class Phase4Tests(unittest.TestCase):
    def test_weapon_batch_probability_and_guarantees(self):
        data = weapon_template(); data["draws"] = 1
        result = analyze_weapon(data)
        self.assertAlmostEqual(result["metrics"]["six_star_total"]["expected"], .4, places=10)
        self.assertAlmostEqual(result["metrics"]["up"]["expected"], .1, places=10)
        self.assertAlmostEqual(result["metrics"]["weighted"]["distribution"]["mass"], 1.0, places=12)
        forced = weapon_template(); forced["draws"] = 4; forced["initial"]["no_six_batches"] = 3
        with self.assertRaises(ImpossibleRecord):
            forced["observed"]["records"] = [{"batch": 1, "up": 0, "off": 0}]
            analyze_weapon(forced)
        forced["observed"]["records"] = [{"batch": 1, "up": 0, "off": 1}]
        self.assertTrue(analyze_weapon(forced)["record_validation"]["valid"])

    def test_weapon_guarantee_batch_outcomes_and_reward_boundaries(self):
        ordinary = _base_distribution(0, 0, False)
        self.assertAlmostEqual(sum(probability for _, _, probability in ordinary), 1.0)
        six_forced = _base_distribution(3, 0, False)
        self.assertTrue(all(up + off > 0 for up, off, _ in six_forced))
        up_forced = _base_distribution(0, 7, False)
        self.assertTrue(all(up > 0 for up, _, _ in up_forced))

        for batches, expected in ((10, {"non_up_choice": 1}),
                                  (18, {"non_up_choice": 1, "up_gift": 1}),
                                  (26, {"non_up_choice": 2, "up_gift": 1}),
                                  (34, {"non_up_choice": 2, "up_gift": 2})):
            data = weapon_template(); data["draws"] = batches
            rewards = analyze_weapon(data, method="simulate", samples=1000, seed=3)["rewards"]
            self.assertEqual({item["kind"]: item["amount"] for item in rewards}, expected)
        data = weapon_template(); data["draws"] = 18
        notes = {item["kind"]: item["note"] for item in analyze_weapon(data, method="simulate", samples=1000, seed=3)["rewards"]}
        self.assertIn("每8批交替", notes["non_up_choice"])
        self.assertIn("每16批一次", notes["up_gift"])

    def test_weapon_once_only_up_guarantee_is_consumed_only_when_due(self):
        # A normal UP before the seven-batch drought does not consume the once-only guarantee.
        self.assertEqual(_next_state((0, 0, False), 1, 0), (0, 0, False))
        # Any UP in the eligible eighth batch fulfills and consumes it, including a natural UP
        # among items 1–9; then item 10 is ordinary under the caller-confirmed rule.
        self.assertEqual(_next_state((0, 7, False), 1, 0), (0, 0, True))
        self.assertEqual(_next_state((0, 7, True), 1, 0), (0, 0, True))
        already_used = _base_distribution(0, 7, True)
        self.assertTrue(any(up == 0 for up, _, _ in already_used))

        data = weapon_template(); data["draws"] = 1
        data["initial"]["no_up_batches"] = 7
        data["initial"]["up_guarantee_used"] = True
        data["observed"]["records"] = [{"batch": 1, "up": 0, "off": 0}]
        self.assertTrue(analyze_weapon(data)["record_validation"]["valid"])

    def test_ba_fes_profile_and_history_are_separate_from_ordinary(self):
        fes = profiles()["ba-cn-fes-6pct"]
        data = template(fes); data["draws"] = 10
        result = analyze_grouped(data)
        self.assertAlmostEqual(result["metrics"]["six_star_total"]["expected"], .6)
        self.assertAlmostEqual(result["metrics"]["up"]["expected"], .07)
        payload = __import__("endfield_luck.grouped", fromlist=["catalog"]).catalog("blue_archive")
        history_fes = [banner for banner in payload["banners"] if banner["type"] == "ba-cn-fes-6pct"]
        self.assertTrue(history_fes)
        self.assertTrue(all("国际服" in banner["note"] or "国服概率边界" in banner["note"] for banner in history_fes))

    def test_arknights_historical_dual_up_names_and_categories(self):
        payload = __import__("endfield_luck.grouped", fromlist=["catalog"]).catalog("arknights")
        banner = next(item for item in payload["banners"] if "将雪投火" in item["name"])
        self.assertEqual(banner["profile_id"], "ak-cn-limited-dual-70")
        self.assertEqual(banner["up_ids"], ["up1", "up2"])
        characters = {item["id"]: item["name"] for item in banner["characters"]}
        self.assertEqual([characters["up1"], characters["up2"]], ["塔露拉", "冻河"])

    def test_arknights_resident_history_has_2026_standard_and_kernel_rotation(self):
        payload = __import__("endfield_luck.grouped", fromlist=["catalog"]).catalog("arknights")
        standard = [item for item in payload["banners"] if item["id"].startswith("ak-standard-")]
        kernel = [item for item in payload["banners"] if item["id"].startswith("ak-kernel-")]
        self.assertEqual(len(standard), 24)
        self.assertEqual(len(kernel), 20)
        self.assertEqual({item["profile_id"] for item in standard}, {"ak-cn-standard-dual-selection"})
        self.assertEqual({item["profile_id"] for item in kernel}, {"ak-cn-kernel-dual-selection"})
        latest = next(item for item in standard if item["id"].endswith("-198"))
        self.assertEqual(latest["name"], "常驻标准寻访 198 · 娜仁图亚 / 霍尔海雅")
        self.assertEqual(latest["characters"][0]["name"], "娜仁图亚")

    def test_weapon_simulation_seed_and_rewards(self):
        data = weapon_template(); data["draws"] = 18
        first = analyze_weapon(data, method="simulate", samples=3000, seed=11)
        second = analyze_weapon(data, method="simulate", samples=3000, seed=11)
        self.assertEqual(first["metrics"], second["metrics"])
        self.assertEqual({reward["kind"] for reward in first["rewards"]}, {"non_up_choice", "up_gift"})

    def test_dual_up_metrics_are_separate(self):
        data = template(profiles()["ak-cn-standard-dual-selection"])
        data["draws"] = 1
        data["observed"]["records"] = [{"pull": 1, "category": "up1"}]
        result = analyze_grouped(data)
        self.assertIn("up1", result["metrics"]); self.assertIn("up2", result["metrics"])
        self.assertEqual(result["metrics"]["up1"]["actual"], "1")
        self.assertEqual(result["metrics"]["up2"]["actual"], "0")
        self.assertAlmostEqual(result["metrics"]["up1"]["expected"], .005)

    def test_history_banners_are_exposed_without_changing_profiles(self):
        for game in ("blue_archive", "arknights"):
            payload = _catalog_payload() if game == "endfield" else __import__("endfield_luck.grouped", fromlist=["catalog"]).catalog(game)
            self.assertTrue(payload["banners"])
            self.assertTrue(payload["templates"])
            json.dumps(payload, ensure_ascii=False)

    def test_weapon_http_dispatch(self):
        data = weapon_template(); data["draws"] = 1
        self.assertFalse(data["initial"]["up_guarantee_used"])
        result = analyze_payload({"input": data})
        self.assertEqual(result["rule_snapshot_id"], data["profile_id"])
        self.assertEqual(result["metrics"]["six_star_total"]["actual"], "0")


if __name__ == "__main__":
    unittest.main()
