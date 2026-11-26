import json
import unittest

from webapp.server import _catalog_payload, _example_payload, analyze_payload


class WebAppTests(unittest.TestCase):
    def test_catalog_templates_cover_editable_pool_types(self):
        catalog = _catalog_payload()
        self.assertTrue(catalog["banners"])
        self.assertEqual(set(catalog["templates"]), {banner["id"] for banner in catalog["banners"]})
        self.assertTrue({"chartered", "reconstruction", "standard", "weapon"}.issubset({banner["type"] for banner in catalog["banners"]}))
        for template in catalog["templates"].values():
            if template.get("profile_id") == "endfield-weapon-basic-20261126":
                self.assertEqual(template["observed"], {"records": []})
                self.assertIn("no_six_batches", template["initial"])
            else:
                self.assertEqual(template["observed"]["mode"], "counts")
                self.assertEqual(template["plan"][0]["source"], "normal")

    def test_full_normal_record_analysis_accepts_selected_characters(self):
        catalog = _catalog_payload()
        banner = next(item for item in catalog["banners"] if item["type"] == "chartered")
        data = catalog["templates"][banner["id"]]
        data["plan"][0]["count"] = 1
        data["observed"] = {"mode": "full", "segments": [{
            "six_stars": [{"pull": 1, "character_id": banner["up_id"]}],
        }]}
        result = analyze_payload({"input": data, "method": "exact"})
        self.assertEqual(result["record_validation"]["mode"], "full")
        self.assertEqual(result["metrics"]["up"]["actual"], "1")

    def test_standard_total_uses_full_record_reserve_id(self):
        catalog = _catalog_payload()
        banner = next(item for item in catalog["banners"] if item["type"] == "standard")
        data = catalog["templates"][banner["id"]]
        data["plan"][0]["count"] = 1
        data["observed"] = {"mode": "full", "segments": [{
            "six_stars": [{"pull": 1, "character_id": "__six_star__"}],
        }]}
        result = analyze_payload({"input": data, "method": "exact"})
        self.assertEqual(result["primary_metric"], "six_star_total")
        self.assertEqual(result["metrics"]["six_star_total"]["actual"], "1")

    def test_api_examples_and_exact_result(self):
        examples = _example_payload()
        self.assertEqual(len(examples), 4)
        result = analyze_payload({"input": next(x["input"] for x in examples if x["id"] == "individual-weights"), "method": "exact"})
        self.assertEqual(result["method"], "finite_state_dynamic_programming_float64")
        self.assertIn("逐角色综合评分", result["markdown"])
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_api_simulation_and_invalid_method(self):
        example = next(x["input"] for x in _example_payload() if x["id"] == "individual-weights")
        result = analyze_payload({"input": example, "method": "simulate", "samples": 3000, "seed": 7})
        self.assertEqual(result["computation"]["samples"], 3000)
        self.assertEqual(result["computation"]["seed"], 7)
        with self.assertRaises(ValueError):
            analyze_payload({"input": example, "method": "bad"})


if __name__ == "__main__":
    unittest.main()
