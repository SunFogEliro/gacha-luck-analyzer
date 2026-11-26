from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPushButton, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)

from .catalog import scope_id
from .editor import form_integer
from .errors import InputError

POOL_NAMES = {"chartered": "特许寻访", "reconstruction": "重构寻访", "standard": "基础寻访", "celebration": "庆典寻访"}


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    widget.verticalHeader().setVisible(False)
    widget.setAlternatingRowColors(True)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setMinimumHeight(105)
    return widget


def item(widget, row, column, value, editable=True):
    result = QTableWidgetItem("" if value is None else str(value))
    if not editable:
        result.setFlags(result.flags() & ~Qt.ItemFlag.ItemIsEditable)
    widget.setItem(row, column, result)
    return result


def cell(widget, row, column):
    value = widget.item(row, column)
    return value.text().strip() if value else ""


def combo(choices, value=None):
    result = QComboBox()
    for label, data in choices:
        result.addItem(label, data)
    index = result.findData(value)
    result.setCurrentIndex(max(0, index))
    return result


class RecordEditor(QWidget):
    plan_changed = Signal()

    def __init__(self):
        super().__init__()
        self.data = None
        self.loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("按实际先后顺序分段。普通抽与加急分开填写；加急必须有已获得的余额。"))
        self.plan_table = table(["卡池", "抽取来源", "抽数", "凭证来源"])
        self.plan_table.setMaximumHeight(170)
        self.plan_table.verticalHeader().setDefaultSectionSize(43)
        layout.addWidget(self.plan_table)
        actions = QHBoxLayout()
        add = QPushButton("＋ 添加抽取段")
        add.clicked.connect(self.add_segment)
        remove = QPushButton("删除选中段")
        remove.clicked.connect(self.remove_segment)
        reset = QPushButton("从零开始：填写新池初始状态")
        reset.clicked.connect(self.zero_initial)
        actions.addWidget(add)
        actions.addWidget(remove)
        actions.addStretch()
        actions.addWidget(reset)
        layout.addLayout(actions)
        layout.addWidget(QLabel("初始状态必须明确填写。最终垫抽可留空，仅用于校验实际记录。"))
        self.pity_table = table(["六星保底共享组", "初始连续未出六星数（0–79）", "最终垫抽（可选）"])
        self.pity_table.setMaximumHeight(112)
        layout.addWidget(self.pity_table)
        self.scope_table = table(["120 / 奖励作用域", "初始普通累计", "初始120保障", "初始加急余额", "已有待转情报书", "最终120（可选）"])
        self.scope_table.setMaximumHeight(150)
        self.scope_table.verticalHeader().setDefaultSectionSize(43)
        layout.addWidget(self.scope_table)
        tickets = QHBoxLayout()
        tickets.addWidget(QLabel("已有下一期专有凭证"))
        self.tickets = QLineEdit("{}")
        self.tickets.setPlaceholderText('没有填 {}；有则填 {"卡池ID": 10}')
        tickets.addWidget(self.tickets)
        layout.addLayout(tickets)
        bar = QHBoxLayout()
        self.mode = combo([("简易模式 · 各角色数量", "counts"), ("完整模式 · 六星出货点", "full")], "counts")
        self.mode.currentIndexChanged.connect(lambda: self.observed_stack.setCurrentIndex(self.mode.currentIndex()))
        bar.addWidget(self.mode)
        bar.addStretch()
        self.add_record = QPushButton("＋ 六星出货点")
        self.add_record.clicked.connect(lambda: self.append_record())
        bar.addWidget(self.add_record)
        remove_record = QPushButton("删除选中出货点")
        remove_record.clicked.connect(self.remove_record)
        bar.addWidget(remove_record)
        layout.addLayout(bar)
        self.observed_stack = QStackedWidget()
        self.counts_table = table(["抽取段", "角色ID", "角色", "实际六星数量"])
        self.records_table = table(["抽取段（从1起）", "该段第几抽", "角色ID", "当期UP（可空）", "保底标志（可空）"])
        self.records_table.setToolTip("UP填 true / false 或留空。标志填 none / six_star_pity / first_up_120 或留空。")
        self.observed_stack.addWidget(self.counts_table)
        self.observed_stack.addWidget(self.records_table)
        layout.addWidget(self.observed_stack, 1)
        self.pity_keys = []
        self.scope_keys = []

    def set_document(self, data):
        self.loading = True
        self.data = deepcopy(data)
        self.plan_table.setRowCount(0)
        for segment in data["plan"]:
            self._append_segment(segment)
        self._resize_plan()
        self._build_initial()
        self._build_counts(data.get("observed", {}).get("segments", []), data.get("observed", {}).get("mode", "counts"))
        self.records_table.setRowCount(0)
        if data["observed"]["mode"] == "full":
            for index, observation in enumerate(data["observed"]["segments"]):
                for record in observation["six_stars"]:
                    self.append_record(index + 1, record)
        self.mode.setCurrentIndex(0 if data["observed"]["mode"] == "counts" else 1)
        self.tickets.setText(json.dumps(data["initial"].get("tickets", {}), ensure_ascii=False))
        self.loading = False
        self.plan_changed.emit()

    def _append_segment(self, segment):
        row = self.plan_table.rowCount()
        self.plan_table.insertRow(row)
        banners = [(banner["name"], banner["id"]) for banner in self.data["banners"]]
        for column, choices, value in [(0, banners, segment["banner_id"]),
                (1, [("普通寻访", "normal"), ("独立加急", "expedited")], segment["source"]),
                (3, [("自有寻访", "external"), ("情报书专有凭证", "book_ticket")], segment.get("funding", "external"))]:
            field = combo(choices, value)
            self.plan_table.setCellWidget(row, column, field)
            field.currentIndexChanged.connect(self._plan_edited)
        count = QSpinBox()
        count.setRange(0, 10000)
        count.setValue(segment["count"])
        count.valueChanged.connect(self._plan_edited)
        self.plan_table.setCellWidget(row, 2, count)

    def plan(self):
        return [{"banner_id": self.plan_table.cellWidget(row, 0).currentData(),
                 "source": self.plan_table.cellWidget(row, 1).currentData(),
                 "count": self.plan_table.cellWidget(row, 2).value(),
                 "funding": self.plan_table.cellWidget(row, 3).currentData()}
                for row in range(self.plan_table.rowCount())]

    def _plan_edited(self):
        if self.loading or not self.data:
            return
        saved = {}
        for row in range(self.counts_table.rowCount()):
            saved[(cell(self.counts_table, row, 0), cell(self.counts_table, row, 1))] = cell(self.counts_table, row, 3)
        self._build_counts([])
        for row in range(self.counts_table.rowCount()):
            value = saved.get((cell(self.counts_table, row, 0), cell(self.counts_table, row, 1)))
            if value is not None:
                item(self.counts_table, row, 3, value)
        self.plan_changed.emit()

    def _resize_plan(self):
        self.plan_table.setFixedHeight(min(180, 40 + 43 * self.plan_table.rowCount()))

    def _build_initial(self):
        initial = self.data["initial"]
        final = self.data["observed"].get("final_state", {})
        self.pity_keys = sorted({banner["type"] for banner in self.data["banners"]})
        self.pity_table.clearContents()
        self.pity_table.setRowCount(len(self.pity_keys))
        self.pity_table.setFixedHeight(min(140, 39 + 30 * len(self.pity_keys)))
        for row, key in enumerate(self.pity_keys):
            item(self.pity_table, row, 0, POOL_NAMES[key], False)
            item(self.pity_table, row, 1, initial["pity"].get(key))
            item(self.pity_table, row, 2, final.get("pity", {}).get(key))
        by_scope = {scope_id(banner): banner for banner in self.data["banners"]}
        self.scope_keys = sorted(by_scope)
        self.scope_table.clearContents()
        self.scope_table.setRowCount(len(self.scope_keys))
        self.scope_table.setFixedHeight(min(190, 40 + 43 * len(self.scope_keys)))
        for row, key in enumerate(self.scope_keys):
            banner = by_scope[key]
            state = initial["scopes"].get(key, {})
            item(self.scope_table, row, 0, key, False)
            self.scope_table.item(row, 0).setToolTip(banner["name"])
            item(self.scope_table, row, 1, state.get("normal_count"))
            choices = [("请选择", None), ("尚未获得普通UP", True), ("已获得普通UP", False)]
            if banner["type"] == "standard":
                choices = [("不适用", None)]
            self.scope_table.setCellWidget(row, 2, combo(choices, state.get("guarantee_pending")))
            item(self.scope_table, row, 3, state.get("expedited_remaining"))
            self.scope_table.setCellWidget(row, 4, combo([("无", False), ("有", True)], state.get("book_pending", False)))
            self.scope_table.setCellWidget(row, 5, combo([("不填写", None), ("尚未完成", True), ("已完成", False)],
                final.get("guarantee_pending", {}).get(key)))

    def _build_counts(self, observations, mode="counts"):
        banners = {banner["id"]: banner for banner in self.data["banners"]}
        self.counts_table.setRowCount(0)
        for index, segment in enumerate(self.plan()):
            banner = banners[segment["banner_id"]]
            characters = banner.get("characters") or [{"id": "__six_star__", "name": "六星总数"}]
            counts = observations[index].get("counts", {}) if index < len(observations) else {}
            if mode == "full" and index < len(observations):
                counts = {}
                for record in observations[index].get("six_stars", []):
                    key = record["character_id"]
                    counts[key] = counts.get(key, 0) + 1
            for character in characters:
                row = self.counts_table.rowCount()
                self.counts_table.insertRow(row)
                for column, value in enumerate([index + 1, character["id"], character.get("name", character["id"]), counts.get(character["id"], 0)]):
                    item(self.counts_table, row, column, value, editable=column == 3)

    def add_segment(self):
        if not self.data:
            return
        self._append_segment({"banner_id": self.data["banners"][0]["id"], "source": "normal", "count": 0})
        self._resize_plan()
        self._plan_edited()

    def remove_segment(self):
        row = self.plan_table.currentRow()
        if row >= 0 and self.plan_table.rowCount() > 1:
            self.plan_table.removeRow(row)
            self._resize_plan()
            # Position-based observations after this row would refer to a new
            # segment. Clear them rather than reassigning a character silently.
            self._build_counts([])
            self.records_table.setRowCount(0)
            self.plan_changed.emit()

    def append_record(self, segment=1, record=None):
        record = record or {}
        row = self.records_table.rowCount()
        self.records_table.insertRow(row)
        up = record.get("is_up")
        values = [segment, record.get("pull"), record.get("character_id"),
                  "" if up is None else str(up).lower(), record.get("trigger")]
        for column, value in enumerate(values):
            item(self.records_table, row, column, value)

    def remove_record(self):
        if self.records_table.currentRow() >= 0:
            self.records_table.removeRow(self.records_table.currentRow())

    def zero_initial(self):
        for row in range(self.pity_table.rowCount()):
            item(self.pity_table, row, 1, 0)
            item(self.pity_table, row, 2, None)
        for row, key in enumerate(self.scope_keys):
            item(self.scope_table, row, 1, 0)
            item(self.scope_table, row, 3, 0)
            field = self.scope_table.cellWidget(row, 2)
            field.setCurrentIndex(max(0, field.findData(None if key == "standard" else True)))
            self.scope_table.cellWidget(row, 4).setCurrentIndex(0)
            self.scope_table.cellWidget(row, 5).setCurrentIndex(0)
        self.tickets.setText("{}")

    def document(self):
        data = deepcopy(self.data)
        data["plan"] = self.plan()
        used = {segment["banner_id"] for segment in data["plan"]}
        by_id = {banner["id"]: banner for banner in data["banners"]}
        used_types = {by_id[key]["type"] for key in used}
        used_scopes = {scope_id(by_id[key]) for key in used}
        pity, scopes, final_pity, final_pending = {}, {}, {}, {}
        for row, key in enumerate(self.pity_keys):
            if key not in used_types:
                continue
            pity[key] = form_integer(cell(self.pity_table, row, 1), "初始六星垫抽")
            if cell(self.pity_table, row, 2):
                final_pity[key] = form_integer(cell(self.pity_table, row, 2), "最终垫抽")
        for row, key in enumerate(self.scope_keys):
            if key not in used_scopes:
                # Preserve explicitly supplied dormant states, such as a
                # previous banner's intelligence book, without inventing any.
                if key in self.data["initial"]["scopes"]:
                    scopes[key] = deepcopy(self.data["initial"]["scopes"][key])
                continue
            pending = self.scope_table.cellWidget(row, 2).currentData()
            if key != "standard" and pending is None:
                raise InputError("请选择初始120保障状态。")
            scopes[key] = {"normal_count": form_integer(cell(self.scope_table, row, 1), "初始普通累计"),
                "guarantee_pending": pending,
                "expedited_remaining": form_integer(cell(self.scope_table, row, 3), "初始加急余额"),
                "book_pending": self.scope_table.cellWidget(row, 4).currentData()}
            final = self.scope_table.cellWidget(row, 5).currentData()
            if key != "standard" and final is not None:
                final_pending[key] = final
        try:
            tickets = json.loads(self.tickets.text())
        except ValueError as error:
            raise InputError("专有凭证须填写JSON对象，例如 {}。") from error
        data["initial"] = {"pity": pity, "scopes": scopes, "tickets": tickets}
        mode = self.mode.currentData()
        observations = [{"counts": {}} if mode == "counts" else {"six_stars": []} for _ in data["plan"]]
        if mode == "counts":
            for row in range(self.counts_table.rowCount()):
                index = int(cell(self.counts_table, row, 0)) - 1
                observations[index]["counts"][cell(self.counts_table, row, 1)] = form_integer(cell(self.counts_table, row, 3), "实际六星数量")
        else:
            for row in range(self.records_table.rowCount()):
                index = form_integer(cell(self.records_table, row, 0), "出货段号") - 1
                if not 0 <= index < len(observations):
                    raise InputError("六星出货点的段号不存在。")
                record = {"pull": form_integer(cell(self.records_table, row, 1), "出货抽数"),
                          "character_id": cell(self.records_table, row, 2)}
                up = cell(self.records_table, row, 3).lower()
                if up:
                    if up not in ("true", "false"):
                        raise InputError("完整记录的当期UP列只接受 true、false 或留空。")
                    record["is_up"] = up == "true"
                if cell(self.records_table, row, 4):
                    record["trigger"] = cell(self.records_table, row, 4)
                observations[index]["six_stars"].append(record)
            for observation in observations:
                observation["six_stars"].sort(key=lambda record: record["pull"])
        data["observed"] = {"mode": mode, "segments": observations}
        if final_pity or final_pending:
            data["observed"]["final_state"] = {"pity": final_pity, "guarantee_pending": final_pending}
        return data


class DistributionChart(QWidget):
    def __init__(self):
        super().__init__()
        import matplotlib
        matplotlib.rcParams["font.family"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
        matplotlib.rcParams["axes.unicode_minus"] = False
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        self.figure = Figure(figsize=(7, 3.2), dpi=100, facecolor="#ffffff")
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas)
        self.canvas.setMinimumHeight(260)

    def show_metric(self, name, metric):
        import numpy as np
        self.figure.clear()
        axes = self.figure.add_subplot(111)
        points = metric["distribution"].get("points", [])
        unit = float(Fraction(metric["unit"]))
        xs = np.array([point[0] for point in points], dtype=float) * unit
        ys = np.array([point[1] for point in points], dtype=float)
        actual = float(Fraction(metric["actual"]))
        if len(points) <= 180:
            spacing = float(np.min(np.diff(xs))) if len(xs) > 1 else max(unit, abs(actual) * .05, .2)
            axes.bar(xs, ys * 100, width=spacing * .7, color="#159e96", alpha=.85, label="同条件分布")
            ylabel = "概率（%）"
        else:
            # Sum actual probability masses into bins; this is a display-only
            # histogram and never changes ranks or scores.
            axes.hist(xs, bins=100, weights=ys * 100, color="#159e96", alpha=.85, label="同条件分布（合并显示）")
            ylabel = "区间概率（%）"
        axes.axvline(actual, color="#ec7349", linewidth=2, label=f"你的结果 {metric['actual']}")
        axes.set_xlabel(name)
        axes.set_ylabel(ylabel)
        axes.spines[["top", "right"]].set_visible(False)
        axes.spines[["left", "bottom"]].set_color("#d1dbe1")
        axes.tick_params(colors="#526474", labelsize=9)
        axes.grid(axis="y", color="#e8eef2", alpha=.8)
        axes.set_axisbelow(True)
        axes.legend(frameon=False, fontsize=9)
        self.figure.tight_layout(pad=1.4)
        self.canvas.draw_idle()
