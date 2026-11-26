from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from tests.helpers import ROOT, RULES, example, request, scope
from endfield_luck.cli import main
from endfield_luck.errors import ImpossibleRecord, InputError
from endfield_luck.input import AnalysisRequest, read_json
from endfield_luck.numeric import Weights
from endfield_luck.plan import compile_plan
from endfield_luck.rules import RuleSet
from endfield_luck.validation import validate_observation


class InputTests(unittest.TestCase):
    def test_no_silent_initial_defaults(self):
        for path in [("initial",), ("initial", "pity", "chartered"),
                     ("initial", "scopes", "chartered:demo-abcd", "normal_count"),
                     ("initial", "scopes", "chartered:demo-abcd", "guarantee_pending"),
                     ("initial", "scopes", "chartered:demo-abcd", "expedited_remaining")]:
            data = example()
            parent = data
            for part in path[:-1]:
                parent = parent[part]
            del parent[path[-1]]
            with self.subTest(path=path), self.assertRaises(InputError):
                request(data)

    def test_count_types_and_boundaries(self):
        for value in [-1, 1.5, True, "2", 10001]:
            data = example()
            data["plan"][0]["count"] = value
            with self.subTest(value=value), self.assertRaises(InputError):
                request(data)
        for value in [-1, 80, True]:
            data = example()
            data["initial"]["pity"]["chartered"] = value
            with self.assertRaises(InputError):
                request(data)

    def test_invalid_weights_and_missing_identity(self):
        for values in [{"A": 0, "B": 0, "C": 0, "D": 0},
                       {"A": -1, "B": 1, "C": 1, "D": 1},
                       {"A": "NaN", "B": 1, "C": 1, "D": 1},
                       {"A": "Infinity", "B": 1, "C": 1, "D": 1}, {"A": 5, "off": 1}]:
            data = example()
            data["weights"] = values
            with self.assertRaises(InputError):
                request(data)

    def test_decimal_ties_use_exact_integers(self):
        values = Weights.from_mapping({"A": "0.1", "B": "0.2", "C": "0.3"}, ("A", "B", "C"))
        self.assertEqual(values.units[0] + values.units[1], values.units[2])

    def test_reconstruction_rejects_limited_off_and_mixed_families(self):
        data = example("reconstruction-inheritance")
        data["banners"][0]["characters"][1]["kind"] = "limited"
        with self.assertRaises(InputError):
            request(data)
        data = example("reconstruction-inheritance")
        data["banners"][1]["family_id"] = "A-reruns"
        with self.assertRaises(InputError):
            request(data)

    def test_invalid_initial_guarantee_and_reward_inventory(self):
        for initial in [scope(120), scope(0, False), scope(29, True, 10), scope(0, True, 0, True)]:
            data = example()
            data["initial"]["scopes"]["chartered:demo-abcd"] = initial
            with self.assertRaises(InputError):
                request(data)

    def test_counts_must_fit_segment_and_roster(self):
        for counts in [{"not-in-pool": 1}, {"A": 3}, {"A": 2, "B": 1}, {"A": -1}, {"A": True}]:
            data = example()
            data["observed"]["segments"][0]["counts"] = counts
            with self.assertRaises(InputError):
                request(data)

    def test_full_order_duplicates_and_out_of_range(self):
        for records in [[{"pull": 0, "character_id": "A"}],
                        [{"pull": 3, "character_id": "A"}],
                        [{"pull": 1, "character_id": "A"}, {"pull": 1, "character_id": "B"}],
                        [{"pull": 2, "character_id": "A"}, {"pull": 1, "character_id": "B"}]]:
            data = example()
            data["observed"] = {"mode": "full", "segments": [{"six_stars": records}]}
            with self.assertRaises(InputError):
                request(data)

    def test_impossible_80_without_six_in_full_and_counts(self):
        for mode in ["full", "counts"]:
            data = example()
            data["initial"]["pity"]["chartered"] = 0
            data["plan"][0]["count"] = 80
            data["observed"] = {"mode": mode, "segments": [{"six_stars": []} if mode == "full" else {"counts": {}}]}
            req = request(data)
            with self.assertRaises(ImpossibleRecord):
                validate_observation(req, RULES, compile_plan(req, RULES))

    def test_impossible_120_without_up_in_counts(self):
        data = example()
        data["initial"]["pity"]["chartered"] = 0
        data["plan"][0]["count"] = 120
        data["observed"]["segments"][0]["counts"] = {"D": 2}
        req = request(data)
        with self.assertRaises(ImpossibleRecord):
            validate_observation(req, RULES, compile_plan(req, RULES))

    def test_full_record_checks_up_and_guarantee_flags(self):
        for record in [{"pull": 1, "character_id": "A", "is_up": False},
                       {"pull": 1, "character_id": "A", "trigger": "first_up_120"}]:
            data = example()
            data["observed"] = {"mode": "full", "segments": [{"six_stars": [record]}]}
            req = request(data)
            with self.assertRaises(ImpossibleRecord):
                validate_observation(req, RULES, compile_plan(req, RULES))

    def test_full_and_count_final_mismatch(self):
        for mode in ["counts", "full"]:
            data = example()
            data["observed"] = {"mode": mode, "segments": [{"counts": {"A": 1}} if mode == "counts" else
                {"six_stars": [{"pull": 1, "character_id": "A"}]}], "final_state": {"pity": {"chartered": 0}}}
            req = request(data)
            with self.assertRaises(ImpossibleRecord):
                validate_observation(req, RULES, compile_plan(req, RULES))

    def test_resource_snapshot_matches_immutable_source(self):
        source = ROOT / "data/rules/endfield/user-confirmed-cn-2026-11-25-r1.json"
        resource = ROOT / "src/endfield_luck/resources/user-confirmed-cn-2026-11-25-r1.json"
        self.assertEqual(source.read_bytes(), resource.read_bytes())
        self.assertEqual(RuleSet.load().sha256, RULES.sha256)

    def test_changed_rules_cannot_masquerade_as_same_calculation(self):
        modified = json.loads(RULES.canonical_json)
        modified["common_normal_six_star"]["base_probability"] = "0.01"
        changed = RuleSet.from_dict(modified)
        self.assertNotEqual(changed.sha256, RULES.sha256)
        self.assertEqual(RULES.hazard(0).numerator, 1)
        self.assertEqual(RULES.hazard(0).denominator, 125)
        modified["first_up_guarantee"]["one_time"] = False
        with self.assertRaises(InputError):
            RuleSet.from_dict(modified)


class CliTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".local/test-artifacts"
        parent.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=parent)
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def call(self, arguments):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(arguments)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_exports_reviewable_json_and_markdown(self):
        json_path, markdown_path = self.root / "报告.json", self.root / "报告.md"
        code, output, error = self.call(["analyze", str(ROOT / "examples/individual-weights.json"),
            "--json", str(json_path), "--markdown", str(markdown_path)])
        self.assertEqual(code, 0, error)
        result = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(result["method"], "finite_state_dynamic_programming_float64")
        self.assertIn("74.511111%", output)
        self.assertEqual(markdown_path.read_text(encoding="utf-8"), output.rstrip() + "\n")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_validate_subcommand(self):
        code, output, error = self.call(["validate", str(ROOT / "examples/chartered-expedited-120.json")])
        self.assertEqual(code, 0, error)
        self.assertIn("记录有效", output)

    def test_cli_invalid_input_no_partial_report(self):
        source = self.root / "bad.json"
        data = example()
        del data["initial"]
        source.write_text(json.dumps(data), encoding="utf-8")
        destination = self.root / "report.json"
        code, output, error = self.call(["analyze", str(source), "--json", str(destination)])
        self.assertEqual(code, 2)
        self.assertIn("错误", error)
        self.assertFalse(destination.exists())

    def test_duplicate_fields_and_nonfinite_json_rejected(self):
        path = self.root / "duplicate.json"
        for text in ['{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}']:
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(InputError):
                read_json(path)

    def test_cannot_overwrite_input_or_use_same_outputs(self):
        source = ROOT / "examples/individual-weights.json"
        code, _, error = self.call(["analyze", str(source), "--json", str(source)])
        self.assertEqual(code, 2)
        destination = self.root / "same"
        code, _, error = self.call(["analyze", str(source), "--json", str(destination), "--markdown", str(destination)])
        self.assertEqual(code, 2)
        self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
