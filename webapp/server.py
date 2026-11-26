from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from endfield_luck.application import analyze
from endfield_luck.catalog import Catalog, empty_input
from endfield_luck.errors import AnalyzerError
from endfield_luck.exact import ExactOptions
from endfield_luck.input import AnalysisRequest, read_json
from endfield_luck.report import markdown_report
from endfield_luck.rules import RuleSet
from endfield_luck.simulation import SimulationOptions, simulate
from endfield_luck.grouped import analyze_grouped, catalog as grouped_catalog
from endfield_luck.weapon import analyze_weapon, catalog as weapon_catalog, PROFILE_ID as WEAPON_PROFILE_ID, template as weapon_template

STATIC = Path(__file__).with_name("static")
RULES = RuleSet.load()
CATALOG = Catalog.load()
EXAMPLES = ROOT / "examples"


def _catalog_snapshots() -> list[Catalog]:
    """Load versioned on-disk snapshots, retaining each one's rule history."""
    paths = sorted((ROOT / "data" / "catalog").glob("catalog-*.json"))
    catalogs = [Catalog.load(path) for path in paths]
    return catalogs or [CATALOG]


def _catalog_payload() -> dict:
    """Read the newest local catalog snapshot so the browser can refresh rosters."""
    catalog = max(_catalog_snapshots(), key=lambda item: (item.created_at, item.id))
    banners = [banner for banner in catalog.banners if banner.get("status") == "ready"]
    weapon = weapon_catalog()
    banners.extend(weapon["banners"])
    templates = {banner["id"]: empty_input(banner, banner["rule_snapshot_id"]) for banner in banners if banner["type"] != "weapon"}
    templates.update(weapon["templates"])
    return {"id": catalog.id, "source": "user_confirmed", "banners": banners, "templates": templates}


def _rules_by_id():
    rules = {RULES.id: RULES}
    for catalog in _catalog_snapshots():
        rules.update({rule.id: rule for rule in catalog.rules})
    return rules


def _example_payload() -> list[dict]:
    labels = {
        "individual-weights": "逐角色偏好示例（5 / 3 / 0.3 / 4）",
        "chartered-expedited-120": "特许120保障与独立加急",
        "reconstruction-inheritance": "重构同系列继承",
        "standard-80": "基础80抽六星总数",
    }
    return [{"id": path.stem, "name": labels.get(path.stem, path.stem),
             "input": read_json(path)} for path in sorted(EXAMPLES.glob("*.json"))]


def analyze_payload(payload: dict) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("input"), dict):
        raise ValueError("请求体必须包含input对象。")
    game = payload["input"].get("game_id", "endfield")
    if game not in ("endfield", "blue_archive", "arknights"):
        raise ValueError("未知游戏，请重新选择游戏。")
    if game != "endfield":
        return analyze_grouped(payload["input"], method=payload.get("method", "exact"),
                               samples=payload.get("samples", 50000), seed=payload.get("seed"),
                               max_seconds=payload.get("max_seconds", 45), max_cells=payload.get("max_cells", 16_000_000))
    if payload["input"].get("profile_id") == WEAPON_PROFILE_ID:
        return analyze_weapon(payload["input"], method=payload.get("method", "exact"),
                              samples=payload.get("samples", 50000), seed=payload.get("seed"),
                              max_seconds=payload.get("max_seconds", 45), max_cells=payload.get("max_cells", 16_000_000))
    rule_id = payload["input"].get("rule_snapshot_id")
    rules = _rules_by_id().get(rule_id)
    if rules is None:
        raise ValueError("输入引用的规则快照不在当前卡池目录中。请更新卡池数据后再试。")
    request = AnalysisRequest.from_dict(payload["input"], rules)
    method = payload.get("method", "exact")
    if method == "exact":
        result = analyze(request, rules, options=ExactOptions(
            max_cells=int(payload.get("max_cells", 8_000_000)),
            max_states=int(payload.get("max_states", 10_000)),
            max_seconds=float(payload.get("max_seconds", 60))))
    elif method == "simulate":
        samples = payload.get("samples")
        result = simulate(request, rules, options=SimulationOptions(
            seconds=float(payload.get("seconds", 5)), seed=payload.get("seed"),
            samples=int(samples) if samples is not None else None))
    else:
        raise ValueError("method只能是exact或simulate。")
    result["markdown"] = markdown_report(result)
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "GachaLuckWeb/0.3"

    def log_message(self, format, *args):
        return

    def _send(self, status, body, content_type="application/json; charset=utf-8"):
        raw = body if isinstance(body, bytes) else body.encode("utf-8") if isinstance(body, str) else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/health":
                return self._send(200, {"ok": True, "app_id": "gacha-luck-analyzer", "version": "0.3-web", "engine": RULES.id})
            if path == "/api/games":
                return self._send(200, [{"id": "endfield", "name": "明日方舟：终末地"},
                                        {"id": "blue_archive", "name": "蔚蓝档案（国服）"},
                                        {"id": "arknights", "name": "明日方舟（国服）"}])
            if path == "/api/examples":
                return self._send(200, _example_payload())
            if path == "/api/catalog":
                game = parse_qs(urlparse(self.path).query).get("game", ["endfield"])[0]
                return self._send(200, _catalog_payload() if game == "endfield" else grouped_catalog(game))
            if path in ("/", "/index.html"):
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path.startswith("/static/"):
                file = (STATIC / path.removeprefix("/static/")).resolve()
                if STATIC not in file.parents or not file.is_file():
                    return self._send(404, {"error": "资源不存在。"})
                mime = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}.get(file.suffix, "application/octet-stream")
                return self._send(200, file.read_bytes(), mime)
            return self._send(404, {"error": "路径不存在。"})
        except (AnalyzerError, ValueError) as error:
            return self._send(400, {"error": str(error)})
        except OSError as error:
            return self._send(500, {"error": str(error)})

    def do_POST(self):
        if urlparse(self.path).path != "/api/analyze":
            return self._send(404, {"error": "路径不存在。"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError("请求体大小不合法。")
            result = analyze_payload(json.loads(self.rfile.read(length).decode("utf-8")))
            return self._send(200, result)
        except (AnalyzerError, ValueError, TypeError, json.JSONDecodeError) as error:
            return self._send(400, {"error": str(error)})
        except Exception as error:
            return self._send(500, {"error": f"分析器内部错误：{error}"})


def main(argv=None):
    parser = argparse.ArgumentParser(description="启动终末地抽卡运气分析器本地网页")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"终末地抽卡运气分析器网页已启动：http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
