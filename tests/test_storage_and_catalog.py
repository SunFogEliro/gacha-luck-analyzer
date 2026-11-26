from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest

from tests.helpers import ROOT, RULES, example, request
from endfield_luck.application import analyze
from endfield_luck.catalog import Catalog, fetch_catalog
from endfield_luck.errors import InputError
from endfield_luck.storage import Store


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".local/test-artifacts"
        parent.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=parent)
        self.path = Path(self.temp.name) / "history.sqlite3"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_history_round_trip_survives_catalog_update_and_restart(self):
        original = Catalog.load()
        self.store.install_catalog(original)
        result = analyze(request(), RULES)
        key = self.store.save_analysis(result, "逐角色记录")
        changed = json.loads(original.canonical_json)
        changed["snapshot_id"] = "next-catalog"
        changed["banners"][0]["name"] = "更新后的显示名"
        self.store.install_catalog(Catalog.from_dict(changed))
        self.store.set_preference("seconds", 15)
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.load_analysis(key), result)
        self.assertEqual(self.store.history()[0]["title"], "逐角色记录")
        self.assertEqual(self.store.preference("seconds"), 15)
        self.assertEqual(self.store.load_catalog(original.id).canonical_json, original.canonical_json)

    def test_same_snapshot_id_cannot_be_overwritten_and_import_rolls_back(self):
        original = Catalog.load()
        self.assertTrue(self.store.install_catalog(original))
        self.assertFalse(self.store.install_catalog(original))
        changed = json.loads(original.canonical_json)
        changed["banners"][0]["name"] = "冲突名称"
        with self.assertRaises(InputError):
            self.store.install_catalog(Catalog.from_dict(changed))
        changed["snapshot_id"] = "new-catalog"
        changed["rules"][0]["common_normal_six_star"]["base_probability"] = ".01"
        with self.assertRaises(InputError):
            self.store.install_catalog(Catalog.from_dict(changed))
        self.assertEqual(len(self.store.catalogs()), 1)
        self.assertEqual(self.store.load_catalog(original.id).sha256, original.sha256)

    def test_tampered_report_or_database_is_detected(self):
        result = analyze(request(), RULES)
        changed = deepcopy(result)
        changed["input_snapshot"]["weights"]["A"] = "2"
        with self.assertRaises(InputError):
            self.store.save_analysis(changed, "bad")
        self.assertEqual(self.store.history(), [])
        key = self.store.save_analysis(result, "valid")
        with self.store.db:
            self.store.db.execute("UPDATE analyses SET payload='{}' WHERE id=?", (key,))
        with self.assertRaises(InputError):
            self.store.load_analysis(key)


class CatalogTests(unittest.TestCase):
    def test_seed_catalog_matches_packaged_copy_and_pending_not_computable(self):
        resource = ROOT / "src/endfield_luck/resources/catalog-cn-20261125-r1.json"
        self.assertEqual(resource.read_bytes(), (ROOT / "data/catalog/catalog-cn-20261125-r1.json").read_bytes())
        catalog = Catalog.load()
        self.assertEqual(len(catalog.banners), 8)
        self.assertEqual(sum(b["status"] == "pending" for b in catalog.banners), 3)
        self.assertEqual(catalog.rules[0].sha256, RULES.sha256)

    def test_invalid_catalog_never_becomes_available(self):
        original = json.loads(Catalog.load().canonical_json)
        for mutation in [lambda d: d.update(region="EN"),
                         lambda d: d["banners"].append(d["banners"][0]),
                         lambda d: d["banners"][0].update(rule_snapshot_id="unknown"),
                         lambda d: d["banners"][0].update(type="celebration"),
                         lambda d: d["banners"][1]["characters"][1].update(kind="limited"),
                         lambda d: d["banners"][0].update(opens_at="yesterday"),
                         lambda d: d["banners"][0].update(source_urls=["http://bad"]),
                         lambda d: d["banners"][-1].update(pending_reason="")]:
            changed = deepcopy(original)
            mutation(changed)
            with self.assertRaises(InputError):
                Catalog.from_dict(changed)

    def test_https_update_uses_bounded_download_and_validates_payload(self):
        catalog = Catalog.load()
        class Response(io.BytesIO):
            headers = {}
            def geturl(self):
                return "https://example.org/catalog.json"
        class Opener:
            def open(self, request, timeout):
                self.timeout = timeout
                return Response(catalog.canonical_json.encode("utf-8"))
        opener = Opener()
        self.assertEqual(fetch_catalog("https://example.org/catalog.json", opener=opener).sha256, catalog.sha256)
        self.assertEqual(opener.timeout, 15)
        for url in ["http://example.org/c.json", "file:///c:/catalog.json", "https://user:pass@example.org/c.json"]:
            with self.assertRaises(InputError):
                fetch_catalog(url, opener=opener)
        class TooLarge:
            def open(self, request, timeout):
                response = Response(b'{}')
                response.headers = {"Content-Length": str(20 * 1024 * 1024)}
                return response
        with self.assertRaises(InputError):
            fetch_catalog("https://example.org/catalog.json", opener=TooLarge())


if __name__ == "__main__":
    unittest.main()
