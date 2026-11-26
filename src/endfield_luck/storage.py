"""SQLite snapshots. Saved analyses retain their complete original provenance."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import uuid

from .errors import InputError


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def user_data_dir() -> Path:
    override = os.environ.get("ENDFIELD_LUCK_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    root = os.environ.get("LOCALAPPDATA")
    return (Path(root) if root else Path.home() / "AppData/Local") / "EndfieldLuckAnalyzer"


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else user_data_dir() / "history.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            self.close()
            raise InputError("本地数据库由较新版本创建，请使用新版分析器打开。")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS rules (
                id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS catalogs (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                sha256 TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, title TEXT NOT NULL,
                method TEXT NOT NULL, percentile REAL NOT NULL,
                rule_id TEXT NOT NULL REFERENCES rules(id),
                input_sha256 TEXT NOT NULL, result_sha256 TEXT NOT NULL,
                payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS analysis_date ON analyses(created_at DESC);
            CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            PRAGMA user_version=1;
        """)

    def _put_rule(self, value):
        from .rules import RuleSet
        rules = RuleSet.from_dict(value)
        previous = self.db.execute("SELECT sha256 FROM rules WHERE id=?", (rules.id,)).fetchone()
        if previous and previous[0] != rules.sha256:
            raise InputError(f"规则ID {rules.id} 已存在且内容不同；更新须使用新快照ID。")
        self.db.execute("INSERT OR IGNORE INTO rules VALUES (?, ?, ?)", (rules.id, rules.sha256, rules.canonical_json))
        return rules

    def install_catalog(self, catalog) -> bool:
        payload = catalog.canonical_json
        previous = self.db.execute("SELECT sha256 FROM catalogs WHERE id=?", (catalog.id,)).fetchone()
        if previous and previous[0] != catalog.sha256:
            raise InputError("相同目录快照ID的内容不能被替换，请使用新ID。")
        with self.db:
            for rules in catalog.rules:
                self._put_rule(json.loads(rules.canonical_json))
            self.db.execute("INSERT OR IGNORE INTO catalogs VALUES (?, ?, ?, ?)",
                (catalog.id, catalog.created_at, catalog.sha256, payload))
        return previous is None

    def catalogs(self) -> list[dict]:
        return [dict(row) for row in self.db.execute("SELECT id,created_at,sha256 FROM catalogs ORDER BY created_at DESC, rowid DESC")]

    def load_catalog(self, key: str):
        from .catalog import Catalog
        row = self.db.execute("SELECT payload,sha256 FROM catalogs WHERE id=?", (key,)).fetchone()
        if row is None or digest(row[0]) != row[1]:
            raise InputError("目录快照不存在或完整性校验失败。")
        return Catalog.from_dict(json.loads(row[0]))

    def save_analysis(self, result: dict, title: str) -> str:
        key = uuid.uuid4().hex
        payload = canonical(result)
        # Validate hashes before committing any row. These are snapshots, not a
        # reference to whatever rules/input happen to be active next time.
        from .input import AnalysisRequest
        from .rules import RuleSet
        rules = RuleSet.from_dict(result["rule_snapshot"])
        request = AnalysisRequest.from_dict(result["input_snapshot"], rules)
        if rules.sha256 != result["rule_sha256"] or request.sha256 != result["input_sha256"]:
            raise InputError("分析报告的规则／输入哈希不匹配。")
        with self.db:
            self._put_rule(result["rule_snapshot"])
            self.db.execute("INSERT INTO analyses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, datetime.now(timezone.utc).isoformat(timespec="microseconds"), title,
                 result["method"], result["metrics"][result["primary_metric"]]["rank"]["midrank"],
                 rules.id, request.sha256, digest(payload), payload))
        return key

    def history(self) -> list[dict]:
        return [dict(row) for row in self.db.execute("SELECT id,created_at,title,method,percentile,rule_id FROM analyses ORDER BY created_at DESC")]

    def load_analysis(self, key: str) -> dict:
        row = self.db.execute("SELECT payload,result_sha256 FROM analyses WHERE id=?", (key,)).fetchone()
        if row is None or digest(row[0]) != row[1]:
            raise InputError("分析不存在或报告完整性校验失败。")
        return json.loads(row[0])

    def set_preference(self, key: str, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES (?, ?)", (key, canonical(value)))

    def preference(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def close(self):
        self.db.close()
