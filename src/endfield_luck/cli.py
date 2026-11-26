from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from .application import analyze
from .errors import AnalysisCancelled, AnalyzerError
from .exact import ExactOptions
from .input import AnalysisRequest
from .plan import compile_plan
from .report import markdown_report
from .replay import replay_options
from .rules import RuleSet
from .simulation import SimulationOptions, simulate
from .validation import validate_observation


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="终末地六星运气分析：逐角色权重与真实保底状态")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in [("analyze", "计算精确运气报告"), ("validate", "仅校验记录是否合法")]:
        command = sub.add_parser(name, help=help_text)
        command.add_argument("input", type=Path, help="抽卡记录JSON")
        command.add_argument("--rules", type=Path, help="指定不可变规则快照")
        if name == "analyze":
            command.add_argument("--json", type=Path, dest="json_output", help="导出含实际分布的JSON")
            command.add_argument("--markdown", type=Path, help="导出可阅读报告")
            command.add_argument("--max-cells", type=int, default=8_000_000)
            command.add_argument("--max-states", type=int, default=10_000)
            command.add_argument("--max-seconds", type=float, default=60)
            command.add_argument("--progress", action="store_true", help="在stderr显示进度")
            command.add_argument("--method", choices=("exact", "simulate"), default="exact")
            command.add_argument("--seconds", type=float, default=5.0, help="模拟时间预算")
            command.add_argument("--seed", type=int, help="模拟种子")
            command.add_argument("--samples", type=int, help="按固定有效样本数复现")
            command.add_argument("--replay", type=Path, help="按既有JSON报告的种子和批计划重放")
    args = parser.parse_args(argv)
    last_progress = [0.0]

    def progress(phase, done, total, states):
        now = time.perf_counter()
        if args.progress and (now - last_progress[0] >= 0.5 or done == total):
            print(f"{phase}: {done}/{total}, states={states}", file=sys.stderr)
            last_progress[0] = now

    def simulation_progress(snapshot):
        if args.progress:
            print(f"模拟 {snapshot['completed']} 人，{snapshot['elapsed_seconds']:.2f}秒，"
                  f"百分位 {snapshot['midrank'] * 100:.3f}%", file=sys.stderr)

    try:
        rules = RuleSet.load(args.rules)
        request = AnalysisRequest.load(args.input, rules)
        if args.command == "validate":
            result = validate_observation(request, rules, compile_plan(request, rules))
            print(f"记录有效；模式{result.mode}；合法最终状态{len(result.final_states)}种。")
            return 0
        outputs = [path.resolve() for path in (args.json_output, args.markdown) if path]
        protected = {args.input.resolve()}
        if args.rules:
            protected.add(args.rules.resolve())
        if len(outputs) != len(set(outputs)) or protected.intersection(outputs):
            raise AnalyzerError("输出路径不可重复，也不能覆盖输入或规则文件。")
        if args.method == "simulate":
            if args.replay:
                previous = json.loads(args.replay.read_text(encoding="utf-8-sig"))
                options = replay_options(previous, request, rules)
            else:
                options = SimulationOptions(args.seconds, args.seed, args.samples)
            result = simulate(request, rules, options=options, progress=simulation_progress)
        else:
            options = ExactOptions(args.max_cells, args.max_states, args.max_seconds)
            result = analyze(request, rules, options=options, include_points=True, progress=progress)
        markdown = markdown_report(result)
        if args.json_output:
            _write_atomic(args.json_output, json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        if args.markdown:
            _write_atomic(args.markdown, markdown)
        print(markdown, end="")
        return 0
    except KeyboardInterrupt:
        print("计算已停止，未导出未完成的精确分布。", file=sys.stderr)
        return 130
    except (AnalyzerError, ValueError, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
