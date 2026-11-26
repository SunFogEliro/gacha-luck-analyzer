"""Start the local web server, verify readiness, then open its browser page."""
from __future__ import annotations

import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import webbrowser

ROOT = Path(__file__).resolve().parents[1]


def health(port: int) -> dict | None:
    connection = HTTPConnection("127.0.0.1", port, timeout=.5)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        data = json.loads(response.read(65536))
        return data if response.status == 200 and isinstance(data, dict) else None
    except (OSError, ValueError):
        return None
    finally:
        connection.close()


def compatible(data: dict | None) -> bool:
    return bool(data and data.get("ok") is True and data.get("app_id") == "gacha-luck-analyzer"
                and data.get("version") == "0.3-web")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="启动本地网页分析器并检查服务状态")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口须在1至65535之间。")
    url = f"http://127.0.0.1:{args.port}/"
    current = health(args.port)
    if current and not compatible(current):
        print(f"端口{args.port}仍运行其他版本，请关闭旧网页服务后重试，或使用 --port 指定其他端口。", file=sys.stderr)
        return 1
    if not compatible(current):
        log_path = ROOT / "out" / "web-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        with log_path.open("ab") as log:
            process = subprocess.Popen([sys.executable, "-u", "-m", "webapp.server", "--port", str(args.port)],
                                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=environment,
                                       creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if compatible(health(args.port)):
                break
            if process.poll() is not None:
                print(f"网页服务启动失败，错误已保存在：{log_path}", file=sys.stderr)
                return 1
            time.sleep(.15)
        else:
            print(f"网页服务尚未就绪，请查看：{log_path}", file=sys.stderr)
            return 1
    print(f"网页分析器已就绪：{url}", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
