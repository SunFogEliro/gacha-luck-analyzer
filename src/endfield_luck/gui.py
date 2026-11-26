from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import threading

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QStackedWidget, QTableWidgetItem, QTextBrowser,
    QVBoxLayout, QWidget)

from . import __version__
from .application import analyze
from .catalog import Catalog, fetch_catalog
from .cli import _write_atomic
from .editor import fresh_document, selected_characters
from .errors import AnalyzerError, AnalysisCancelled, InputError
from .exact import ExactOptions
from .gui_widgets import DistributionChart, POOL_NAMES, RecordEditor, cell, combo, item, table
from .input import AnalysisRequest, read_json
from .report import markdown_report
from .replay import replay_options
from .rules import RuleSet
from .simulation import SimulationOptions, simulate
from .storage import Store

METRIC_NAMES = {"weighted": "逐角色综合评分", "six_star_total": "六星总出货", "up": "当期UP获取", "off": "非UP获取情况"}

STYLE = """
QMainWindow, QWidget#shell { background: #f2f5f7; color: #203342; }
QWidget { font-family: 'Microsoft YaHei UI', 'Microsoft YaHei'; font-size: 13px; color: #203342; }
QFrame#sidebar { background: #102b35; border: none; }
QFrame#sidebar QLabel { color: #eef8f7; background: transparent; }
QLabel#brand { font-size: 22px; font-weight: 700; }
QLabel#eyebrow { font-size: 11px; color: #a5c9c9; letter-spacing: 1px; }
QListWidget#nav { border: none; background: transparent; color: #b7cdd1; outline: none; }
QListWidget#nav::item { height: 44px; padding-left: 14px; border-radius: 7px; margin: 3px 0; }
QListWidget#nav::item:selected { background: #23515a; color: #ffffff; }
QListWidget#nav::item:hover { background: #193d47; }
QLabel#pageTitle { font-size: 25px; font-weight: 700; }
QLabel#muted { color: #617584; }
QLabel#hero { font-size: 36px; font-weight: 700; color: #116e6b; }
QLabel#status { color: #4e6674; padding: 7px; }
QFrame#card { border: 1px solid #dce6eb; background: white; border-radius: 12px; }
QPushButton { border: 1px solid #cedce2; background: white; padding: 8px 15px; border-radius: 6px; }
QPushButton:hover { background: #e9f4f3; border-color: #4faaa3; }
QPushButton:disabled { color: #a0adb5; background: #eff3f5; }
QPushButton#primary { background: #147f79; border: 1px solid #147f79; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #096b66; }
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox { border: 1px solid #cedce2; background: white; padding: 6px; border-radius: 5px; min-height: 20px; }
QTableWidget { border: 1px solid #dce6eb; background: white; alternate-background-color: #f5f9fa; gridline-color: #eaf0f3; border-radius: 6px; }
QTableWidget::item { padding: 3px; }
QHeaderView::section { background: #eaf1f3; color: #4d6572; border: none; padding: 8px 5px; font-weight: 600; }
QTextBrowser { background: white; border: 1px solid #dce6eb; border-radius: 8px; padding: 12px; }
QScrollArea { border: none; background: transparent; }
QProgressBar { border: none; border-radius: 5px; background: #dce7eb; text-align: center; min-height: 13px; }
QProgressBar::chunk { background: #20a399; border-radius: 5px; }
QSplitter::handle { background: #e5ecef; height: 5px; }
"""


def wrapped(text, name=None):
    label = QLabel(text)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    return label


def button(text, action, primary=False):
    value = QPushButton(text)
    if primary:
        value.setObjectName("primary")
    value.clicked.connect(action)
    return value


def card():
    widget = QFrame()
    widget.setObjectName("card")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(12)
    return widget, layout


class AnalysisWorker(QThread):
    progress = Signal(dict)
    result_ready = Signal(object)
    failed = Signal(str)

    def __init__(self, request, rules, method, options):
        super().__init__()
        self.request, self.rules, self.method, self.options = request, rules, method, options
        self.stop = threading.Event()

    def run(self):
        try:
            if self.method == "simulate":
                result = simulate(self.request, self.rules, options=self.options,
                    progress=self.progress.emit, cancelled=self.stop.is_set)
            else:
                result = analyze(self.request, self.rules, options=self.options, cancelled=self.stop.is_set,
                    progress=lambda phase, done, total, states: self.progress.emit(
                        {"phase": phase, "done": done, "total": total, "states": states}))
            self.result_ready.emit(result)
        except Exception as error:
            self.failed.emit(str(error) or type(error).__name__)


class UpdateWorker(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        try:
            self.ready.emit(fetch_catalog(self.url))
        except Exception as error:
            self.failed.emit(str(error))


class MainWindow(QMainWindow):
    def __init__(self, store=None, *, smoke=False):
        super().__init__()
        # The offscreen Qt platform and restricted Windows profiles may not
        # enumerate system fonts. Load the installed Windows font files too.
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
            path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
            if path.exists():
                QFontDatabase.addApplicationFont(str(path))
        self.store = store or Store()
        self.smoke = smoke
        self.worker = None
        self.update_worker = None
        self.result = None
        self.document = None
        self.weight_ids = []
        self.rules = RuleSet.load()
        self.catalog = Catalog.load()
        self.store.install_catalog(self.catalog)
        active_id = self.store.preference("active_catalog")
        if active_id:
            try:
                self.catalog = self.store.load_catalog(active_id)
            except InputError:
                pass
        self.setWindowTitle(f"终末地抽卡运气分析器  {__version__}")
        self.resize(1220, 900)
        self.setMinimumSize(1040, 760)
        self.setStyleSheet(STYLE)
        shell = QWidget()
        shell.setObjectName("shell")
        self.setCentralWidget(shell)
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(205)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(18, 30, 18, 20)
        left.addWidget(wrapped("ENDFIELD  /  LUCK", "eyebrow"))
        left.addWidget(wrapped("寻访运气分析", "brand"))
        left.addSpacing(24)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.addItems(["01   首页", "02   游戏与卡池", "03   抽卡记录", "04   角色权重", "05   计算设置", "06   分析报告", "07   历史记录", "08   机制数据库"])
        left.addWidget(self.nav, 1)
        left.addWidget(wrapped(f"六星分析 · 国服\n本地保存  /  v{__version__}", "eyebrow"))
        layout.addWidget(sidebar)
        content = QVBoxLayout()
        content.setContentsMargins(28, 24, 28, 12)
        content.setSpacing(14)
        self.context_label = wrapped("终末地  /  六星角色寻访", "muted")
        content.addWidget(self.context_label)
        self.pages = QStackedWidget()
        content.addWidget(self.pages, 1)
        self.status = wrapped("就绪。选择卡池，或导入已有记录。", "status")
        content.addWidget(self.status)
        layout.addLayout(content, 1)
        self._home_page()
        self._pool_page()
        self._record_page()
        self._weight_page()
        self._settings_page()
        self._report_page()
        self._history_page()
        self._database_page()
        self.nav.currentRowChanged.connect(self._navigate)
        self.nav.setCurrentRow(0)
        self.refresh_catalog_ui()
        self.refresh_history()
        first = next(banner for banner in self.catalog.banners if banner["status"] == "ready")
        self.load_document(fresh_document(first), self._rule_for(first))
        if not smoke and self.store.preference("auto_update", False) and self.update_url.text().strip():
            QTimer.singleShot(1500, self.update_catalog)

    def _page(self, title, subtitle):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(13)
        layout.addWidget(wrapped(title, "pageTitle"))
        layout.addWidget(wrapped(subtitle, "muted"))
        self.pages.addWidget(page)
        return layout

    def _home_page(self):
        layout = self._page("每一份偏好，都有自己的运气", "把真实寻访机制与角色偏好放在一起，看看你的结果在同条件玩家中的位置。")
        widget, body = card()
        body.addWidget(wrapped("你的角色，你来赋值", "hero"))
        body.addWidget(wrapped("给每一位六星设置独立权重。保底、加急和累计奖励按各自规则运作，评分按你的喜好计算。"))
        row = QHBoxLayout()
        row.addWidget(button("选择卡池 →", lambda: self.nav.setCurrentRow(1), True))
        row.addWidget(button("导入记录 JSON", self.import_input))
        row.addStretch()
        body.addLayout(row)
        layout.addWidget(widget)
        widget, body = card()
        body.addWidget(wrapped("从验证过的场景开始", "pageTitle"))
        for name, label in [("individual-weights", "逐角色偏好：5 / 3 / 0.3 / 4"),
                            ("chartered-expedited-120", "120普通抽 + 独立加急：验证保障隔离"),
                            ("reconstruction-inheritance", "重构跨池：同角色复刻继承"),
                            ("standard-80", "基础80抽：只分析六星总数")]:
            body.addWidget(button(label, lambda checked=False, key=name: self.load_example(key)))
        body.addWidget(wrapped("示例使用 A/B/C/D 演示名单；分析真实记录请选具体卡池或导入真实名单。", "muted"))
        layout.addWidget(widget)
        layout.addStretch()

    def _pool_page(self):
        layout = self._page("游戏与卡池", "国服角色寻访。选择卡池后填写初始状态；待确认的多UP池保留在数据库中。")
        row = QHBoxLayout()
        self.pool_type = combo([("全部可用类型", "all"), ("特许寻访", "chartered"), ("重构寻访", "reconstruction"), ("基础寻访", "standard")], "all")
        self.pool_type.currentIndexChanged.connect(self._filter_banners)
        row.addWidget(self.pool_type)
        row.addStretch()
        row.addWidget(button("导入记录 JSON", self.import_input))
        layout.addLayout(row)
        self.banner_list = QListWidget()
        self.banner_list.currentRowChanged.connect(self._banner_details)
        layout.addWidget(self.banner_list, 1)
        self.banner_detail = wrapped("", "muted")
        layout.addWidget(self.banner_detail)
        actions = QHBoxLayout()
        actions.addWidget(button("以此卡池新建记录", self.choose_banner, True))
        actions.addWidget(button("添加到当前跨池记录", self.append_banner))
        actions.addStretch()
        layout.addLayout(actions)

    def _record_page(self):
        layout = self._page("抽卡记录", "相同初始状态、相同抽取计划，才是公平的比较。零六星也要明确填写为0。")
        self.record_editor = RecordEditor()
        self.record_editor.plan_changed.connect(self._update_weights)
        layout.addWidget(self.record_editor, 1)
        row = QHBoxLayout()
        row.addWidget(button("导入记录", self.import_input))
        row.addWidget(button("导出当前输入", self.export_input))
        row.addStretch()
        row.addWidget(button("下一步：角色权重 →", lambda: self.nav.setCurrentRow(3), True))
        layout.addLayout(row)

    def _weight_page(self):
        layout = self._page("让评分贴合你的偏好", "权重仅影响评分。每一次六星，包括权重为0的角色，都会按规则重置六星保底。")
        row = QHBoxLayout()
        row.addWidget(QLabel("UP : 非UP 快捷预设"))
        for up, off in [(1, 1), (2, 1), (3, 1), (5, 1), (1, 0)]:
            row.addWidget(button(f"{up}:{off}", lambda checked=False, a=up, b=off: self.apply_preset(a, b)))
        row.addStretch()
        layout.addLayout(row)
        self.weight_table = table(["角色ID", "角色", "在本计划中的身份", "独立权重"])
        layout.addWidget(self.weight_table, 1)
        layout.addWidget(wrapped("评分 = Σ（该角色实际出货数 × 该角色权重）。支持非负小数与0，至少一项大于0。跨池中同一角色始终使用同一权重。", "muted"))
        layout.addWidget(button("下一步：计算设置 →", lambda: self.nav.setCurrentRow(4), True))

    def _settings_page(self):
        layout = self._page("开始一场公平的比较", "优先使用状态动态规划；复杂跨池或精细权重可选限时模拟。")
        widget, body = card()
        form = QFormLayout()
        form.setSpacing(16)
        self.method = combo([("精确计算 · 状态动态规划", "exact"), ("限时模拟 · NumPy批量", "simulate")], self.store.preference("method", "exact"))
        form.addRow("计算方法", self.method)
        time_row = QWidget()
        times = QHBoxLayout(time_row)
        times.setContentsMargins(0, 0, 0, 0)
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(.05, 3600)
        self.seconds.setDecimals(2)
        self.seconds.setValue(self.store.preference("seconds", 5))
        self.seconds.setSuffix(" 秒")
        for value in (1, 5, 15):
            times.addWidget(button(f"{value}秒", lambda checked=False, n=value: self.seconds.setValue(n)))
        times.addWidget(self.seconds, 1)
        form.addRow("模拟时间", time_row)
        self.seed = QLineEdit()
        self.seed.setPlaceholderText("留空自动生成；报告保存实际种子与批计划")
        form.addRow("随机种子", self.seed)
        self.exact_seconds = QDoubleSpinBox()
        self.exact_seconds.setRange(1, 3600)
        self.exact_seconds.setValue(60)
        self.exact_seconds.setSuffix(" 秒")
        form.addRow("精确计算时间上限", self.exact_seconds)
        body.addLayout(form)
        self.start_button = button("开始分析", self.start_analysis, True)
        body.addWidget(self.start_button)
        body.addWidget(wrapped("模拟可随时停止；已完成的整批玩家会保留。百分位使用并列中间秩，置信范围允许提前停止。", "muted"))
        layout.addWidget(widget)
        widget, body = card()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        body.addWidget(self.progress_bar)
        self.progress_text = wrapped("等待开始", "muted")
        body.addWidget(self.progress_text)
        self.stop_button = button("停止计算并保留有效模拟", self.stop_analysis)
        self.stop_button.setEnabled(False)
        body.addWidget(self.stop_button)
        layout.addWidget(widget)
        layout.addStretch()

    def _report_page(self):
        layout = self._page("你的寻访分析报告", "同分采用中间秩。严格更好、严格更差与同分会分别显示。")
        self.report_headline = wrapped("完成一次分析，即可查看结果", "hero")
        layout.addWidget(self.report_headline)
        self.report_summary = wrapped("", "muted")
        layout.addWidget(self.report_summary)
        row = QHBoxLayout()
        self.chart_metric = QComboBox()
        self.chart_metric.currentIndexChanged.connect(self._plot)
        row.addWidget(self.chart_metric)
        row.addStretch()
        row.addWidget(button("导出JSON", lambda: self.export_result("json")))
        row.addWidget(button("导出报告", lambda: self.export_result("markdown")))
        row.addWidget(button("重放此模拟", self.replay_result))
        layout.addLayout(row)
        split = QSplitter(Qt.Orientation.Vertical)
        upper = QWidget()
        upper_layout = QVBoxLayout(upper)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        self.chart = DistributionChart()
        upper_layout.addWidget(self.chart)
        self.metric_table = table(["评价维度", "实际结果", "同条件期望", "与期望差", "中间秩百分位"])
        self.metric_table.setMaximumHeight(170)
        upper_layout.addWidget(self.metric_table)
        split.addWidget(upper)
        self.report_browser = QTextBrowser()
        self.report_browser.setOpenExternalLinks(True)
        split.addWidget(self.report_browser)
        split.setSizes([475, 165])
        layout.addWidget(split, 1)

    def _history_page(self):
        layout = self._page("历史记录", "结果自动保存在本机，包含完整输入、规则快照、实际分布与随机数运行信息。")
        self.history_table = table(["保存时间（北京时间）", "分析记录", "计算方法", "主百分位"])
        self.history_table.cellDoubleClicked.connect(lambda row, column: self.open_history())
        layout.addWidget(self.history_table, 1)
        row = QHBoxLayout()
        row.addWidget(button("打开报告", self.open_history, True))
        row.addWidget(button("载入输入重新分析", self.reuse_history))
        row.addWidget(button("刷新", self.refresh_history))
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(wrapped(f"数据位置：{self.store.path}", "muted"))

    def _database_page(self):
        layout = self._page("机制与卡池数据库", "目录可热更新。旧目录、规则与历史报告保留为独立快照。")
        row = QHBoxLayout()
        self.catalog_combo = QComboBox()
        self.catalog_combo.currentIndexChanged.connect(self.switch_catalog)
        row.addWidget(self.catalog_combo, 1)
        row.addWidget(button("导入目录JSON", self.import_catalog))
        layout.addLayout(row)
        self.database_table = table(["卡池", "类型", "可用性", "规则／待确认原因"])
        self.database_table.setMaximumHeight(250)
        layout.addWidget(self.database_table)
        self.catalog_info = wrapped("", "muted")
        layout.addWidget(self.catalog_info)
        widget, body = card()
        body.addWidget(wrapped("数据源更新", "pageTitle"))
        self.update_url = QLineEdit(self.store.preference("update_url", ""))
        self.update_url.setPlaceholderText("填入受信任的 HTTPS 卡池目录JSON地址")
        body.addWidget(self.update_url)
        row = QHBoxLayout()
        self.auto_update = QCheckBox("启动时检查此数据源")
        self.auto_update.setChecked(self.store.preference("auto_update", False))
        self.auto_update.toggled.connect(lambda state: self.store.set_preference("auto_update", state))
        row.addWidget(self.auto_update)
        row.addStretch()
        self.update_button = button("检查并导入新快照", self.update_catalog, True)
        row.addWidget(self.update_button)
        body.addLayout(row)
        body.addWidget(wrapped("尚无随应用提供的在线目录服务。可导入本地JSON或填写维护者提供的地址；Wiki网页用于资料核对，不直接当作规则包执行。", "muted"))
        layout.addWidget(widget)
        layout.addStretch()

    def _navigate(self, row):
        self.pages.setCurrentIndex(row)
        if row == 6:
            self.refresh_history()

    def fail(self, error):
        self.status.setText(f"提示：{error}")
        if not self.smoke:
            QMessageBox.warning(self, "请检查输入或设置", str(error))

    def _rule_for(self, banner):
        return next(rule for rule in self.catalog.rules if rule.id == banner["rule_snapshot_id"])

    def refresh_catalog_ui(self):
        self.catalog_combo.blockSignals(True)
        self.catalog_combo.clear()
        for snapshot in self.store.catalogs():
            self.catalog_combo.addItem(snapshot["id"], snapshot["id"])
        self.catalog_combo.setCurrentIndex(max(0, self.catalog_combo.findData(self.catalog.id)))
        self.catalog_combo.blockSignals(False)
        self.database_table.setRowCount(len(self.catalog.banners))
        for row, banner in enumerate(self.catalog.banners):
            values = [banner["name"], POOL_NAMES.get(banner["type"], banner["type"]),
                "可分析" if banner["status"] == "ready" else "待确认",
                banner.get("pending_reason", banner.get("rule_snapshot_id", ""))]
            for column, value in enumerate(values):
                item(self.database_table, row, column, value, False)
        raw = json.loads(self.catalog.canonical_json)
        self.catalog_info.setText(raw.get("notes", "") + "\n当前概率基线来源：用户确认。尚未完成全部历史卡池的Wiki回填。")
        self._filter_banners()

    def switch_catalog(self):
        key = self.catalog_combo.currentData()
        if key and key != self.catalog.id:
            try:
                self.catalog = self.store.load_catalog(key)
                self.store.set_preference("active_catalog", key)
                self.refresh_catalog_ui()
                self.status.setText("已切换目录；当前已载入记录仍保留其原始名单与规则。")
            except (AnalyzerError, ValueError, OSError) as error:
                self.fail(error)

    def _filter_banners(self):
        kind = self.pool_type.currentData()
        self.visible_banners = [banner for banner in self.catalog.banners
            if banner["status"] == "ready" and (kind == "all" or banner["type"] == kind)]
        self.banner_list.clear()
        for banner in self.visible_banners:
            self.banner_list.addItem(f"{banner['name']}\n{POOL_NAMES[banner['type']]}  ·  {banner['version']}")
        if self.visible_banners:
            self.banner_list.setCurrentRow(0)

    def _banner_details(self, row):
        if not 0 <= row < len(getattr(self, "visible_banners", [])):
            self.banner_detail.clear()
            return
        banner = self.visible_banners[row]
        roster = " / ".join(character["name"] for character in banner.get("characters", [])) or "仅分析六星总数"
        urls = "\n".join(banner["source_urls"])
        self.banner_detail.setText(f"六星名单：{roster}\n开放：{banner.get('opening_note', banner.get('opens_at') or '待补充')}"
            f"\n结束：{banner.get('closing_note', banner.get('closes_at') or '待补充')}\n名单资料：{urls or '用户确认范围'}\n概率：用户确认规则基线")

    def choose_banner(self):
        row = self.banner_list.currentRow()
        if row >= 0:
            banner = self.visible_banners[row]
            self.load_document(fresh_document(banner), self._rule_for(banner))
            self.nav.setCurrentRow(2)

    def append_banner(self):
        row = self.banner_list.currentRow()
        if row < 0 or self.document is None:
            return
        try:
            data = self.current_document()
            banner = self.visible_banners[row]
            if banner["rule_snapshot_id"] != self.rules.id:
                raise InputError("一个跨池计划需使用同一机制快照；不同机制版本请分开分析。")
            if any(value["id"] == banner["id"] for value in data["banners"]):
                self.nav.setCurrentRow(2)
                return
            if (banner["type"] == "standard") != all(b["type"] == "standard" for b in data["banners"]):
                raise InputError("基础六星总数分析需独立于角色权重分析。")
            from .catalog import scope_id
            data["banners"].append(deepcopy(banner))
            data["initial"]["pity"].setdefault(banner["type"], None)
            new = fresh_document(banner)
            key = scope_id(banner)
            data["initial"]["scopes"].setdefault(key, new["initial"]["scopes"][key])
            self.load_document(data, self.rules)
            self.nav.setCurrentRow(2)
            self.status.setText("已添加卡池，使用「添加抽取段」安排顺序。新作用域的初始状态需要明确填写。")
        except (AnalyzerError, ValueError, OSError) as error:
            self.fail(error)

    def load_document(self, data, rules):
        self.rules = rules
        self.document = deepcopy(data)
        self.weight_ids = []
        self.weight_table.setRowCount(0)
        self.record_editor.set_document(self.document)
        self._update_weights()
        self.context_label.setText("终末地  /  " + " → ".join(dict.fromkeys(banner["name"] for banner in data["banners"])))

    def _update_weights(self):
        if self.document is None:
            return
        saved = {key: cell(self.weight_table, row, 3) for row, key in enumerate(self.weight_ids)}
        data = deepcopy(self.document)
        data["plan"] = self.record_editor.plan()
        used = {segment["banner_id"] for segment in data["plan"]}
        banners = [banner for banner in data["banners"] if banner["id"] in used]
        characters = selected_characters(data)
        self.weight_ids = [char["id"] for char in characters]
        self.weight_table.setRowCount(len(characters))
        for row, character in enumerate(characters):
            roles = set("当期UP" if banner.get("up_id") == character["id"] else
                "往期限定" if character.get("kind") == "limited" else "常驻" for banner in banners
                if character["id"] in [char["id"] for char in banner.get("characters", [])])
            weight = saved.get(character["id"], data.get("weights", {}).get(character["id"], "5" if "当期UP" in roles else "1"))
            for column, value in enumerate([character["id"], character.get("name", character["id"]), " / ".join(sorted(roles)), weight]):
                item(self.weight_table, row, column, value, column == 3)

    def apply_preset(self, up, off):
        for row in range(self.weight_table.rowCount()):
            item(self.weight_table, row, 3, up if "当期UP" in cell(self.weight_table, row, 2) else off)

    def current_document(self):
        if self.document is None:
            raise InputError("请先选择卡池或导入记录。")
        data = self.record_editor.document()
        data["rule_snapshot_id"] = self.rules.id
        if self.weight_ids:
            data["weights"] = {key: cell(self.weight_table, row, 3) for row, key in enumerate(self.weight_ids)}
        else:
            data.pop("weights", None)
        return data

    def import_input(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入抽卡记录", "", "JSON (*.json)")
        if not path:
            return
        try:
            data = read_json(path)
            if "input_snapshot" in data and "rule_snapshot" in data:
                rules = RuleSet.from_dict(data["rule_snapshot"])
                data = data["input_snapshot"]
            else:
                rule_id = data.get("rule_snapshot_id")
                candidates = [self.rules, *self.catalog.rules, RuleSet.load()]
                rules = next((rule for rule in candidates if rule.id == rule_id), None)
                if rules is None:
                    raise InputError("此记录对应的规则未载入；请先导入对应目录，或导入包含规则快照的报告JSON。")
            AnalysisRequest.from_dict(data, rules)
            self.load_document(data, rules)
            self.nav.setCurrentRow(2)
            self.status.setText("已载入记录。计算时还会校验实际出货路径与保底是否相容。")
        except (AnalyzerError, ValueError, OSError) as error:
            self.fail(error)

    def load_example(self, name):
        try:
            packaged = Path(__file__).parent / "resources/examples" / (name + ".json")
            path = packaged if packaged.exists() else Path(__file__).resolve().parents[2] / "examples" / (name + ".json")
            self.load_document(read_json(path), RuleSet.load())
            self.nav.setCurrentRow(2)
            self.status.setText("已载入演示记录，可直接进入计算设置；示例角色不是历史卡池目录。")
        except (AnalyzerError, OSError, ValueError) as error:
            self.fail(error)

    def export_input(self):
        try:
            data = self.current_document()
            AnalysisRequest.from_dict(data, self.rules)
            path, _ = QFileDialog.getSaveFileName(self, "保存输入", "抽卡记录.json", "JSON (*.json)")
            if path:
                _write_atomic(Path(path), json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
                self.status.setText("已导出当前输入。")
        except (AnalyzerError, OSError, ValueError) as error:
            self.fail(error)

    def start_analysis(self):
        try:
            request = AnalysisRequest.from_dict(self.current_document(), self.rules)
            method = self.method.currentData()
            seed_text = self.seed.text().strip()
            if method == "simulate":
                if seed_text and (not seed_text.isascii() or not seed_text.isdigit()):
                    raise InputError("随机种子须为非负整数或留空。")
                options = SimulationOptions(seconds=self.seconds.value(), seed=int(seed_text) if seed_text else None)
            else:
                options = ExactOptions(max_seconds=self.exact_seconds.value())
            self.store.set_preference("method", method)
            self.store.set_preference("seconds", self.seconds.value())
            self._start_worker(request, self.rules, method, options)
        except (AnalyzerError, ValueError, OSError) as error:
            self.fail(error)

    def _start_worker(self, request, rules, method, options):
        if self.worker and self.worker.isRunning():
            self.fail("当前计算尚未结束。")
            return
        self.nav.setCurrentRow(4)
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.progress_text.setText("正在校验实际记录与初始状态…")
        self.status.setText("后台计算中。可以查看其他页面，或停止计算。")
        self.worker = AnalysisWorker(request, rules, method, options)
        self.worker.progress.connect(self._progress)
        self.worker.result_ready.connect(self._analysis_done)
        self.worker.failed.connect(self._analysis_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _progress(self, snapshot):
        if "completed" in snapshot:
            elapsed = snapshot["elapsed_seconds"]
            remaining = snapshot.get("remaining_seconds")
            time_text = f"已用 {elapsed:.2f} 秒" + (f"  /  剩余 {remaining:.2f} 秒" if remaining is not None else "")
            lo, hi = snapshot["confidence_interval"]
            self.progress_text.setText(f"有效玩家 {snapshot['completed']:,}  ·  {snapshot['players_per_second']:,.0f} 人/秒\n"
                f"{time_text}  ·  当前百分位 {snapshot['midrank']*100:.3f}%\n置信范围 {lo*100:.3f}% — {hi*100:.3f}%")
            if remaining is not None:
                self.progress_bar.setRange(0, 1000)
                self.progress_bar.setValue(min(1000, int(1000 * elapsed / max(elapsed + remaining, .001))))
        else:
            self.progress_bar.setRange(0, max(1, snapshot["total"]))
            self.progress_bar.setValue(snapshot["done"])
            labels = {"state_graph": "建立真实保底状态", **METRIC_NAMES}
            self.progress_text.setText(f"{labels.get(snapshot['phase'], snapshot['phase'])}  {snapshot['done']}/{snapshot['total']}\n"
                f"当前保底业务状态：{snapshot['states']} 种")

    def stop_analysis(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop.set()
            self.stop_button.setEnabled(False)
            self.progress_text.setText("正在停止；模拟将保留完整批次，精确计算需完成分布才有报告。")

    def _analysis_failed(self, message):
        self.progress_text.setText(message)
        self.status.setText(f"本次计算未生成报告：{message}")

    def _worker_finished(self):
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.progress_bar.setRange(0, 1000)
        if self.result is not None:
            self.progress_bar.setValue(1000)

    def _analysis_done(self, result):
        try:
            names = " → ".join(dict.fromkeys(banner["name"] for banner in result["input_snapshot"]["banners"]))
            self.store.save_analysis(result, names)
            self.status.setText("分析完成，已自动保存到本机历史记录。")
        except (AnalyzerError, OSError, ValueError) as error:
            self.status.setText(f"计算完成；保存失败，可先导出报告：{error}")
        self.show_result(result)
        self.refresh_history()
        self.nav.setCurrentRow(5)

    def show_result(self, result):
        self.result = result
        primary = result["metrics"][result["primary_metric"]]
        rank = primary["rank"]
        self.report_headline.setText(f"你的运气百分位  {rank['midrank']*100:.3f}%")
        summary = f"前 {rank['top_midrank']*100:.3f}%（中间秩） · {primary['display_band']}\n"
        summary += f"严格差于你 {rank['lower']*100:.3f}%  /  同分 {rank['tied']*100:.3f}%  /  严格好于你 {rank['higher']*100:.3f}%"
        if result["computation"]["sampling_used"]:
            lo, hi = rank["midrank_confidence_interval"]
            confidence = result["computation"]["confidence_level_simultaneous"] * 100
            summary += f"\n有效样本 {result['computation']['samples']:,} · {confidence:g}%同时置信范围 {lo*100:.3f}% — {hi*100:.3f}%"
        if result["scope"]["demo_catalog"]:
            summary += "\n演示名单 · 请用真实卡池记录进行个人分析"
        self.report_summary.setText(summary)
        self.metric_table.setRowCount(len(result["metrics"]))
        self.chart_metric.blockSignals(True)
        self.chart_metric.clear()
        for row, (name, metric) in enumerate(result["metrics"].items()):
            self.chart_metric.addItem(METRIC_NAMES[name], name)
            values = [METRIC_NAMES[name], metric["actual"], f"{metric['expected']:.5f}",
                      f"{metric['difference_from_expected']:+.5f}", f"{metric['rank']['midrank']*100:.3f}%"]
            for column, value in enumerate(values):
                item(self.metric_table, row, column, value, False)
        self.chart_metric.setCurrentIndex(max(0, self.chart_metric.findData(result["primary_metric"])))
        self.chart_metric.blockSignals(False)
        self.report_browser.setMarkdown(markdown_report(result))
        self._plot()

    def _plot(self):
        if self.result and self.chart_metric.currentData() in self.result["metrics"]:
            name = self.chart_metric.currentData()
            self.chart.show_metric(METRIC_NAMES[name], self.result["metrics"][name])

    def export_result(self, kind):
        if not self.result:
            self.fail("尚无分析报告。")
            return
        suffix = "json" if kind == "json" else "md"
        path, _ = QFileDialog.getSaveFileName(self, "导出分析结果", f"寻访运气报告.{suffix}", f"{suffix.upper()} (*.{suffix})")
        if not path:
            return
        try:
            text = json.dumps(self.result, ensure_ascii=False, indent=2, allow_nan=False) + "\n" if kind == "json" else markdown_report(self.result)
            _write_atomic(Path(path), text)
            self.status.setText(f"已导出：{path}")
        except (ValueError, OSError) as error:
            self.fail(error)

    def replay_result(self):
        if self.result is None or not self.result["computation"]["sampling_used"]:
            self.fail("请选择一份模拟报告；精确计算没有随机批计划。")
            return
        try:
            rules = RuleSet.from_dict(self.result["rule_snapshot"])
            request = AnalysisRequest.from_dict(self.result["input_snapshot"], rules)
            self._start_worker(request, rules, "simulate", replay_options(self.result, request, rules))
        except (AnalyzerError, ValueError) as error:
            self.fail(error)

    def refresh_history(self):
        self.history_rows = self.store.history()
        self.history_table.setRowCount(len(self.history_rows))
        for row, record in enumerate(self.history_rows):
            date = datetime.fromisoformat(record["created_at"]).astimezone(timezone(timedelta(hours=8)))
            method = "限时模拟" if "monte_carlo" in record["method"] else "精确计算"
            for column, value in enumerate([date.strftime("%Y-%m-%d %H:%M:%S"), record["title"], method, f"{record['percentile']*100:.3f}%"]):
                item(self.history_table, row, column, value, False)

    def _selected_history(self):
        row = self.history_table.currentRow()
        if row < 0:
            raise InputError("请先选择一条历史记录。")
        return self.store.load_analysis(self.history_rows[row]["id"])

    def open_history(self):
        try:
            self.show_result(self._selected_history())
            self.nav.setCurrentRow(5)
        except (AnalyzerError, ValueError, OSError) as error:
            self.fail(error)

    def reuse_history(self):
        try:
            result = self._selected_history()
            self.load_document(result["input_snapshot"], RuleSet.from_dict(result["rule_snapshot"]))
            self.nav.setCurrentRow(2)
            self.status.setText("已载入历史输入与当时的规则，可修改权重后重新计算。")
        except (AnalyzerError, ValueError, OSError) as error:
            self.fail(error)

    def import_catalog(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入新卡池目录", "", "JSON (*.json)")
        if path:
            try:
                self._install_catalog(Catalog.load(path))
            except (AnalyzerError, ValueError, OSError) as error:
                self.fail(error)

    def _install_catalog(self, catalog):
        new = self.store.install_catalog(catalog)
        self.catalog = catalog
        self.store.set_preference("active_catalog", catalog.id)
        self.refresh_catalog_ui()
        self.status.setText("已导入新目录快照，历史结果仍保留原规则。" if new else "此目录快照已存在，已切换到该目录。")

    def update_catalog(self):
        if self.update_worker and self.update_worker.isRunning():
            return
        url = self.update_url.text().strip()
        if not url:
            self.fail("请先填写目录JSON的HTTPS地址，或选择导入本地目录。")
            return
        self.store.set_preference("update_url", url)
        self.update_button.setEnabled(False)
        self.status.setText("正在后台下载并校验目录；当前计算与历史记录可以继续使用。")
        self.update_worker = UpdateWorker(url)
        self.update_worker.ready.connect(self._updated_catalog)
        self.update_worker.failed.connect(lambda message: self.status.setText(message))
        self.update_worker.finished.connect(lambda: self.update_button.setEnabled(True))
        self.update_worker.start()

    def _updated_catalog(self, catalog):
        try:
            self._install_catalog(catalog)
        except (AnalyzerError, ValueError, OSError) as error:
            self.fail(error)

    def closeEvent(self, event):
        running = self.worker and self.worker.isRunning()
        updating = self.update_worker and self.update_worker.isRunning()
        if running or updating:
            if running:
                self.stop_analysis()
            self.status.setText("请等待后台计算停止／目录下载结束后关闭窗口。")
            event.ignore()
            return
        self.store.set_preference("update_url", self.update_url.text().strip())
        self.store.close()
        event.accept()


def main(argv=None):
    app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("EndfieldLuckAnalyzer")
    app.setOrganizationName("EndfieldLuckAnalyzer")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    try:
        window = MainWindow()
        window.show()
        return app.exec()
    except Exception as error:
        QMessageBox.critical(None, "启动失败", f"无法启动终末地运气分析器：\n{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
