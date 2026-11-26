"""Validate saved simulation provenance before replaying its batch schedule."""
from __future__ import annotations

import numpy as np

from .errors import InputError
from .simulation import SimulationOptions


def replay_options(previous: dict, request, rules) -> SimulationOptions:
    try:
        if (previous["input_sha256"] != request.sha256 or previous["rule_sha256"] != rules.sha256
                or not previous["computation"]["sampling_used"]):
            raise InputError("复现报告与当前输入／规则快照不同，或报告不是模拟结果。")
        if previous["runtime"]["numpy"] != np.__version__:
            raise InputError("复现需要与原报告相同的NumPy版本。")
        settings = previous["computation"]
        if settings["generator"] != "PCG64":
            raise InputError("不支持该报告的随机数生成器。")
        return SimulationOptions(seed=settings["seed"], samples=settings["samples"],
            replay_batches=tuple(settings["batch_sizes"]), max_batch=settings.get("max_batch", 32768),
            alpha=settings.get("alpha", 0.05))
    except (KeyError, TypeError) as error:
        raise InputError("复现报告缺少有效的运行信息或批计划。") from error
