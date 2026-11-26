"""Versioned data-only updates. Import validates every usable banner and rule."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

from .errors import InputError
from .input import AnalysisRequest, read_json
from .rules import RuleSet
from .storage import canonical, digest


def scope_id(banner: dict) -> str:
    if banner["type"] == "standard":
        return "standard"
    if banner["type"] == "reconstruction":
        return "reconstruction:" + banner["family_id"]
    return "chartered:" + banner["id"]


def empty_input(banner: dict, rule_id: str) -> dict:
    kind = banner["type"]
    data = {"schema_version": 1, "rule_snapshot_id": rule_id, "banners": [banner],
        "initial": {"pity": {kind: 0}, "scopes": {scope_id(banner): {
            "normal_count": 0, "guarantee_pending": None if kind == "standard" else True,
            "expedited_remaining": 0, "book_pending": False}}, "tickets": {}},
        "plan": [{"banner_id": banner["id"], "source": "normal", "count": 0}],
        "observed": {"mode": "counts", "segments": [{"counts": {}}]}}
    if kind != "standard":
        data["weights"] = {char["id"]: "5" if char["id"] == banner["up_id"] else "1" for char in banner["characters"]}
    return data


@dataclass(frozen=True)
class Catalog:
    id: str
    created_at: str
    rules: tuple[RuleSet, ...]
    banners_json: tuple[str, ...]
    canonical_json: str
    sha256: str

    @property
    def banners(self) -> list[dict]:
        return [json.loads(text) for text in self.banners_json]

    @classmethod
    def load(cls, path=None):
        if path is None:
            path = Path(__file__).parent / "resources/catalog-cn-20261125-r1.json"
        return cls.from_dict(read_json(path))

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise InputError("卡池目录只支持schema_version=1。")
        key = data.get("snapshot_id")
        if not isinstance(key, str) or not key.strip() or len(key) > 200:
            raise InputError("目录必须有不超过200字的快照ID。")
        date = data.get("created_at")
        try:
            if not isinstance(date, str) or datetime.fromisoformat(date).tzinfo is None:
                raise ValueError()
        except ValueError as error:
            raise InputError("目录created_at必须含时区。") from error
        if data.get("region") != "CN":
            raise InputError("当前目录仅支持国服CN。")
        if not isinstance(data.get("rules"), list) or not data["rules"]:
            raise InputError("目录需内含不可变规则快照。")
        rules = tuple(RuleSet.from_dict(raw) for raw in data["rules"])
        rule_map = {rule.id: rule for rule in rules}
        if len(rule_map) != len(rules):
            raise InputError("目录有重复规则ID。")
        banners = data.get("banners")
        if not isinstance(banners, list) or not banners or len(banners) > 10000:
            raise InputError("目录需有1至10000个卡池条目。")
        seen = set()
        for banner in banners:
            if not isinstance(banner, dict) or not isinstance(banner.get("id"), str) or not banner["id"] or banner["id"] in seen:
                raise InputError("卡池ID须非空且不可重复。")
            seen.add(banner["id"])
            if banner.get("status") not in ("ready", "pending"):
                raise InputError("卡池状态须为ready或pending。")
            if not isinstance(banner.get("source_urls"), list):
                raise InputError("目录条目须显式记录source_urls。")
            for url in banner["source_urls"]:
                if not isinstance(url, str) or urllib.parse.urlsplit(url).scheme != "https":
                    raise InputError("资料来源必须为HTTPS链接。")
            if banner["status"] == "pending":
                if not isinstance(banner.get("pending_reason"), str) or not banner["pending_reason"].strip():
                    raise InputError("待确认条目须注明原因。")
                continue
            rule = rule_map.get(banner.get("rule_snapshot_id"))
            if rule is None:
                raise InputError("卡池引用的规则不在此目录内。")
            for field in ("opens_at", "closes_at"):
                value = banner.get(field)
                if value is not None:
                    try:
                        if not isinstance(value, str) or datetime.fromisoformat(value).tzinfo is None:
                            raise ValueError()
                    except ValueError as error:
                        raise InputError(f"{field}须为含时区的ISO时间或null。") from error
            if banner.get("opens_at") and banner.get("closes_at"):
                if datetime.fromisoformat(banner["opens_at"]) >= datetime.fromisoformat(banner["closes_at"]):
                    raise InputError("卡池结束时间须晚于开始时间。")
            AnalysisRequest.from_dict(empty_input(banner, rule.id), rule)
        payload = canonical(data)
        return cls(key, date, rules, tuple(canonical(item) for item in banners), payload, digest(payload))


class _HttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise InputError("目录更新不接受重定向至非HTTPS地址。")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def fetch_catalog(url: str, *, opener=None) -> Catalog:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise InputError("请输入不含账号密码的HTTPS目录JSON地址。")
    opener = opener or urllib.request.build_opener(_HttpsRedirect())
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "EndfieldLuckAnalyzer/0.3", "Accept": "application/json"})
        with opener.open(request, timeout=15) as response:
            if urllib.parse.urlsplit(response.geturl()).scheme != "https":
                raise InputError("目录响应必须使用HTTPS。")
            maximum = 10 * 1024 * 1024
            if int(response.headers.get("Content-Length", "0")) > maximum:
                raise InputError("目录超过10MB。")
            content = response.read(maximum + 1)
            if len(content) > maximum:
                raise InputError("目录超过10MB。")
            return Catalog.from_dict(json.loads(content.decode("utf-8-sig")))
    except (OSError, ValueError, UnicodeError, urllib.error.URLError) as error:
        if isinstance(error, InputError):
            raise
        raise InputError(f"目录更新失败：{error}") from error
