from copy import deepcopy
import os
from pathlib import Path
import tempfile
import time
import unittest

from tests.helpers import ROOT, RULES, example

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    from endfield_luck.gui import MainWindow
    from endfield_luck.gui_widgets import cell, item
    HAS_GUI = True
except ImportError:
    HAS_GUI = False

from endfield_luck.application import analyze
from endfield_luck.errors import InputError
from endfield_luck.input import AnalysisRequest
from endfield_luck.storage import Store


@unittest.skipUnless(HAS_GUI, "GUI依赖未安装或当前解释器DLL环境不支持")
class DesktopIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        parent = ROOT / ".local/test-artifacts"
        parent.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=parent)
        self.window = MainWindow(Store(Path(self.temp.name) / "history.sqlite3"), smoke=True)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        if self.window.worker and self.window.worker.isRunning():
            self.window.worker.stop.set()
            self.window.worker.wait(10000)
            self.app.processEvents()
        self.window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def wait_worker(self):
        deadline = time.monotonic() + 15
        while self.window.worker.isRunning() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.app.processEvents()
        self.assertFalse(self.window.worker.isRunning())

    def test_all_eight_pages_render_and_new_record_requires_initial_state(self):
        self.assertEqual(self.window.pages.count(), 8)
        for row in range(8):
            self.window.nav.setCurrentRow(row)
            self.app.processEvents()
        with self.assertRaises(InputError):
            self.window.current_document()
        self.window.record_editor.zero_initial()
        data = self.window.current_document()
        AnalysisRequest.from_dict(data, self.window.rules)
        self.assertEqual(data["initial"]["pity"]["chartered"], 0)

    def test_counts_and_full_form_preserve_exact_inputs(self):
        for name in ["individual-weights", "chartered-expedited-120", "reconstruction-inheritance", "standard-80"]:
            self.window.load_example(name)
            data = self.window.current_document()
            actual = analyze(AnalysisRequest.from_dict(data, RULES), RULES)
            expected = analyze(AnalysisRequest.from_dict(example(name), RULES), RULES)
            self.assertEqual(actual["metrics"], expected["metrics"], name)
            self.assertEqual(actual["rewards"], expected["rewards"], name)

    def test_background_analysis_saves_and_reopens_history(self):
        self.window.load_example("individual-weights")
        self.window.start_analysis()
        self.wait_worker()
        self.assertIsNotNone(self.window.result)
        self.assertAlmostEqual(self.window.result["metrics"]["weighted"]["rank"]["midrank"], .7451111111111111)
        self.assertEqual(len(self.window.store.history()), 1)
        self.window.history_table.selectRow(0)
        self.window.open_history()
        self.assertEqual(self.window.pages.currentIndex(), 5)
        self.window.reuse_history()
        self.assertEqual(self.window.pages.currentIndex(), 2)
        self.assertEqual(self.window.current_document()["weights"], example()["weights"])

    def test_weight_edit_recomputes_distribution(self):
        self.window.load_example("individual-weights")
        first = analyze(AnalysisRequest.from_dict(self.window.current_document(), RULES), RULES)
        self.window.apply_preset(1, 0)
        second = analyze(AnalysisRequest.from_dict(self.window.current_document(), RULES), RULES)
        self.assertNotEqual(first["input_sha256"], second["input_sha256"])
        self.assertNotEqual(first["metrics"]["weighted"]["distribution"], second["metrics"]["weighted"]["distribution"])
        self.assertEqual(first["metrics"]["up"], second["metrics"]["up"])

    def test_simulation_can_stop_without_freezing_and_keeps_completed_results(self):
        self.window.load_example("chartered-expedited-120")
        self.window.method.setCurrentIndex(self.window.method.findData("simulate"))
        self.window.seconds.setValue(15)
        self.window.start_analysis()
        deadline = time.monotonic() + 5
        while "有效玩家" not in self.window.progress_text.text() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.window.stop_analysis()
        self.wait_worker()
        self.assertIsNotNone(self.window.result, self.window.status.text())
        computation = self.window.result["computation"]
        self.assertEqual(computation["stop_reason"], "user_stopped")
        self.assertGreater(computation["samples"], 0)
        self.assertEqual(sum(computation["batch_sizes"]), computation["samples"])


if __name__ == "__main__":
    unittest.main()
