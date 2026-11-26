"""Independent UP/non-UP adapters; no Endfield counters are reused here."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from .errors import ExactLimitError, InputError, ImpossibleRecord, NumericalError
from .exact import DiscreteDistribution, _arithmetic_bound
from .numeric import Weights, fraction_text, integer

PROFILE_DIR = Path(__file__).resolve().parents[2] / "data/games"
PROFILE_FILE = PROFILE_DIR / "cn-grouped-20261126-r1.json"
MAX_DRAWS = 2000
State = tuple[int, int, int, int]  # rarity pity, UP drought, selection used, milestone mask


@dataclass(frozen=True)
class Profile:
    raw_json: str

    @property
    def raw(self) -> dict:
        return json.loads(self.raw_json)

    @property
    def id(self) -> str:
        return self.raw["id"]

    def probability(self, pity: int) -> float:
        raw = self.raw
        if raw["hard"] is not None and pity + 1 >= raw["hard"]:
            return 1.0
        after = raw["soft_after"]
        steps = max(0, pity + 1 - after) if after is not None else 0
        return float(min(Fraction(1), Fraction(raw["base_probability"]) + steps * Fraction(raw["increment"])))


def profiles() -> dict[str, Profile]:
    result = {}
    for path in sorted(PROFILE_FILE.parent.glob("cn-grouped-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data["profiles"]:
            profile = Profile(json.dumps(item, ensure_ascii=False, sort_keys=True))
            if item["id"] in result and result[item["id"]] != profile:
                raise InputError("机制快照ID冲突，旧规则不可被覆盖。")
            result[item["id"]] = profile
    return result


def category_shares(raw: dict) -> dict[str, float]:
    if "category_shares" in raw:
        shares = {key: Fraction(value) for key, value in raw["category_shares"].items()}
        if sum(shares.values()) != 1 or any(value < 0 for value in shares.values()):
            raise InputError("机制中的最高稀有度分类概率不守恒。")
        preferred = list(raw.get("up_ids", ["up"]))
        order = preferred + [key for key in shares if key not in preferred]
        return {key: float(shares[key]) for key in order if key in shares}
    share = Fraction(raw["up_probability"]) / Fraction(raw["base_probability"]) if "up_probability" in raw else Fraction(raw["up_share"])
    return {"up": float(share), "off": float(1 - share)}


def up_ids(raw: dict) -> tuple[str, ...]:
    return tuple(raw.get("up_ids", ["up"]))


def category_labels(raw: dict) -> dict[str, str]:
    return raw.get("category_labels", {"up": "UP", "off": "非UP"})


def template(profile: Profile) -> dict:
    return {"schema_version": 2, "game_id": profile.raw["game_id"], "profile_id": profile.id,
            "draws": 0, "initial": {"pity": 0}, "weights": {key: "1" if key == "off" else "3" for key in category_shares(profile.raw)},
            "observed": {"records": []}}


def catalog(game: str) -> dict:
    superseded = {"ak-cn-standard-selection", "ak-cn-kernel-selection", "ak-cn-limited-70", "ak-cn-legacy-50"}
    selected = [profile for profile in profiles().values() if profile.raw["game_id"] == game and profile.id not in superseded]
    if not selected:
        raise InputError("未知游戏。")
    banners = []
    templates = {}
    for profile in selected:
        raw = profile.raw
        banners.append({"id": profile.id, "type": profile.id, "name": raw["name"],
                        "game_id": game, "rarity": raw["rarity"], "up_id": up_ids(raw)[0], "up_ids": list(up_ids(raw)), "status": "ready",
                        "note": raw["note"], "pity_scope": raw["pity_scope"],
                        "max_pity": raw["hard"] - 1 if raw["hard"] else 0,
                        "source_urls": raw["source_urls"], "source_type": raw["source_type"],
                        "characters": [{"id": key, "name": category_labels(raw)[key], "kind": "standard" if key == "off" else "limited"}
                                       for key in category_shares(raw)]})
        templates[profile.id] = template(profile)
    history_dir = PROFILE_FILE.parent.parent / "history"
    history_paths = sorted(history_dir.glob("cn-banners-*.json"))
    history_path = history_paths[-1] if history_paths else None
    history_id = None
    if history_path is not None:
        history = json.loads(history_path.read_text(encoding="utf-8"))
        history_id = history.get("snapshot_id")
        for item in history.get("banners", []):
            if item.get("game_id") != game or item.get("status") != "ready" or item.get("profile_id") not in templates:
                continue
            profile = profiles()[item["profile_id"]]; raw = profile.raw
            label = item["name"]
            if item.get("up_names"):
                up_label = " / ".join(item["up_names"])
                if not label.endswith(up_label):
                    label += " · " + up_label
            choices = [{"id": key, "name": category_labels(raw)[key], "kind": "standard" if key == "off" else "limited"}
                       for key in category_shares(raw)]
            if game == "arknights" and item.get("up_names") and len(item["up_names"]) == len(up_ids(raw)):
                for up_name, character in zip(item["up_names"], (choice for choice in choices if choice["id"] in up_ids(raw))):
                    character["name"] = up_name
            banner = {"id": item["id"], "profile_id": item["profile_id"], "type": item["profile_id"],
                      "name": label, "game_id": game, "rarity": raw["rarity"], "up_id": up_ids(raw)[0],
                      "up_ids": list(up_ids(raw)), "status": "ready", "note": item.get("note", raw["note"]),
                      "pity_scope": raw["pity_scope"], "max_pity": raw["hard"] - 1 if raw["hard"] else 0,
                      "source_urls": item["source_urls"], "source_type": item["source_type"],
                      "characters": choices}
            banners.append(banner); templates[item["id"]] = template(profile)
    profile_paths = sorted(PROFILE_DIR.glob("cn-grouped-*.json"))
    profile_snapshot = json.loads(profile_paths[-1].read_text(encoding="utf-8")) if profile_paths else {}
    return {"id": f"{profile_snapshot.get('snapshot_id', 'cn-grouped-unknown')}+{history_id or 'no-history'}",
            "source": "region_specific_profiles", "banners": banners,
            "templates": templates}


@dataclass
class Request:
    data: dict
    profile: Profile
    draws: int
    initial_pity: int
    weights: Weights
    observations: dict[int, str]

    @classmethod
    def parse(cls, data: dict):
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data.get("schema_version") != 2:
            raise InputError("UP／非UP模式需要schema_version=2的输入。")
        if not isinstance(data.get("profile_id"), str) or not isinstance(data.get("game_id"), str):
            raise InputError("游戏与机制模板需填写有效的字符串ID。")
        profile = profiles().get(data.get("profile_id"))
        if profile is None or data.get("game_id") != profile.raw["game_id"]:
            raise InputError("游戏与机制模板不匹配，请重新选择模式。")
        draws = integer(data.get("draws"), "本期抽数", maximum=MAX_DRAWS)
        initial = data.get("initial")
        if not isinstance(initial, dict) or set(initial) != {"pity"}:
            raise InputError("initial需明确填写pity；本模式从本期卡池第1抽录起。")
        maximum = profile.raw["hard"] - 1 if profile.raw["hard"] else 0
        pity = integer(initial.get("pity"), "初始最高稀有度垫抽", maximum=maximum)
        if profile.raw["pity_scope"] == "this_limited_banner" and pity:
            raise InputError("限定池从本期第1抽录入，不能继承其他限定池垫抽。")
        categories = tuple(category_shares(profile.raw))
        weights = Weights.from_mapping(data.get("weights"), categories)
        observed = data.get("observed")
        if not isinstance(observed, dict) or set(observed) != {"records"} or not isinstance(observed["records"], list):
            raise InputError("observed需为仅包含records数组的对象。兑换和赠送不填入随机出货记录。")
        records = {}
        for item in observed["records"]:
            if not isinstance(item, dict) or set(item) != {"pull", "category"}:
                raise InputError("每条出货需填写pull和category。")
            pull = integer(item.get("pull"), "出货抽数", minimum=1, maximum=draws)
            if pull in records:
                raise InputError(f"第{pull}抽有重复出货。")
            if item.get("category") not in categories:
                raise InputError(f"出货分类只能为{'、'.join(categories)}。")
            records[pull] = item["category"]
        return cls(json.loads(json.dumps(data)), profile, draws, pity, weights, records)


def _branches(raw: dict, state: State, pull: int, probabilities: tuple[float, ...]):
    pity, drought, used, mask = state
    chance = probabilities[pity]
    shares = category_shares(raw)
    selection = raw["selection"]
    forced = selection == "drought_150_once" and used == 0 and drought >= 150
    milestone = 0
    if selection == "milestones_150_300":
        if pull > 150 and not mask & 1:
            milestone = 1
        elif pull > 300 and not mask & 2:
            milestone = 2
    if forced or milestone:
        shares = {"up": 1.0}
    dual_first = selection == "milestones_dual_150_300" and pull > 150 and not mask & 1
    dual_second = selection == "milestones_dual_150_300" and pull > 300 and mask & 1 and not mask & 2
    if dual_first:
        shares = {"up1": .5, "up2": .5}
    elif dual_second:
        shares = {"up2" if mask >> 2 == 1 else "up1": 1.0}
    tracks_drought = selection == "drought_150_once" and used == 0
    next_drought = drought + 1 if tracks_drought else 0
    if chance < 1:
        yield None, 1 - chance, (pity + 1 if raw["hard"] else 0, next_drought, used, mask)
    for category, share in shares.items():
        if share <= 0:
            continue
        next_mask = mask | milestone
        if dual_first:
            next_mask = mask | 1 | ((1 if category == "up1" else 2) << 2)
        elif dual_second:
            next_mask = mask | 2
        yield category, chance * share, (0, next_drought if category == "off" else 0,
                                      1 if forced else used, next_mask)


def _probabilities(raw: dict, profile: Profile) -> tuple[float, ...]:
    return tuple(profile.probability(pity) for pity in range(raw["hard"] or 1))


def validate(request: Request) -> dict:
    raw = request.profile.raw
    chances = _probabilities(raw, request.profile)
    state = (request.initial_pity, 0, 0, 0)
    log_probability = 0.0
    for pull in range(1, request.draws + 1):
        category = request.observations.get(pull)
        branch = next((item for item in _branches(raw, state, pull, chances) if item[0] == category), None)
        if branch is None or branch[1] <= 0:
            message = "该抽必须获得最高稀有度" if category is None else "该分类与当前选调目标不符"
            raise ImpossibleRecord(f"第{pull}抽记录与所选机制冲突：{message}。请检查垫抽、出货抽数和池型。")
        log_probability += math.log(branch[1])
        state = branch[2]
    return {"valid": True, "mode": "full", "final_pity": state[0],
            "up_drought": state[1], "selection_used": bool(state[2]), "selection_mask": state[3],
            "path_log_probability": log_probability,
            "final_state_used_to_condition_population": False}


class Budget:
    def __init__(self, seconds=45, max_cells=16_000_000):
        integer(max_cells, "精确单元预算", minimum=1)
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
            raise InputError("精确时间上限必须为有限正数。")
        self.start = time.monotonic()
        self.seconds = seconds
        self.max_cells = max_cells

    def check(self, cells=0):
        if time.monotonic() - self.start > self.seconds or cells > self.max_cells:
            raise ExactLimitError("此记录的精确状态超过当前计算预算；未截断尾部概率。可选择模拟计算，或减少单次分析抽数。")


@dataclass(frozen=True)
class Edges:
    """Sorted sparse transitions, evaluated using only NumPy reductions."""

    sources: np.ndarray
    probabilities: np.ndarray
    targets: np.ndarray
    starts: np.ndarray

    @classmethod
    def build(cls, sources, targets, probabilities):
        order = np.argsort(targets, kind="stable")
        ordered_targets = np.asarray(targets, dtype=np.intp)[order]
        starts = np.flatnonzero(np.r_[True, ordered_targets[1:] != ordered_targets[:-1]]) if len(order) else np.array([], dtype=np.intp)
        return cls(np.asarray(sources, dtype=np.intp)[order], np.asarray(probabilities, dtype=float)[order],
                   ordered_targets[starts], starts)

    def push(self, values, *, support=False):
        contributions = values[self.sources]
        if not support:
            contributions *= self.probabilities[:, None]
        if len(self.targets) != len(self.sources):
            reduction = np.logical_or if support else np.add
            contributions = reduction.reduceat(contributions, self.starts, axis=0)
        return contributions


def _graph(request: Request, budget: Budget):
    raw = request.profile.raw
    chances = _probabilities(raw, request.profile)
    states = [(request.initial_pity, 0, 0, 0)]
    masses = np.ones(1)
    categories = tuple(category_shares(raw))
    expected = {key: 0.0 for key in categories}
    steps = []
    stored_edges = 0
    for pull in range(1, request.draws + 1):
        budget.check()
        next_states = []
        indices = {}
        rows = {category: [] for category in (None, *categories)}
        columns = {category: [] for category in rows}
        values = {category: [] for category in rows}
        for source, state in enumerate(states):
            for category, probability, target in _branches(raw, state, pull, chances):
                # Once the remaining horizon cannot trigger selection, all drought
                # ages are observationally equivalent. 2 means safe for this horizon.
                pity, drought, used, mask = target
                if raw["selection"] == "drought_150_once" and used == 0 and drought + request.draws - pull <= 150:
                    target = (pity, 0, 2, mask)
                if target not in indices:
                    indices[target] = len(next_states)
                    next_states.append(target)
                rows[category].append(indices[target])
                columns[category].append(source)
                values[category].append(probability)
        edges = {category: Edges.build(columns[category], rows[category], values[category]) for category in rows}
        following = np.zeros(len(next_states))
        for category, group in edges.items():
            if not len(group.sources):
                continue
            contributions = group.push(masses[:, None])[:, 0]
            following[group.targets] += contributions
            if category:
                expected[category] += float(contributions.sum())
            stored_edges += len(group.sources)
        # Bound the retained graph as well as the score arrays; no paths are pruned.
        budget.check(stored_edges * 8)
        steps.append((len(next_states), edges))
        states, masses = next_states, following
        budget.check(len(states))
    return steps, expected


def _distribution(steps, increments, budget: Budget) -> DiscreteDistribution:
    values = np.ones((1, 1))
    reachable = np.ones((1, 1), dtype=bool)
    operations = 0
    for target_size, edges in steps:
        width = values.shape[1]
        next_width = width + max(increments.values())
        cells = target_size * next_width
        budget.check(cells)
        following = np.zeros((target_size, next_width))
        possible = np.zeros(following.shape, dtype=bool)
        for category, group in edges.items():
            if not len(group.sources):
                continue
            shift = increments[category]
            following[group.targets, shift:shift + width] += group.push(values)
            possible[group.targets, shift:shift + width] |= group.push(reachable, support=True)
            operations += len(group.sources) * (width * 3 + 2)
        values, reachable = following, possible
    mass = values.sum(axis=0)
    support = reachable.any(axis=0)
    operations += int(values.size)
    error = _arithmetic_bound(operations)
    if not np.all(np.isfinite(mass)) or np.any(mass < 0) or abs(math.fsum(mass) - 1) > max(error, 1e-12):
        raise NumericalError("精确分布概率质量不守恒或包含无效数值，未生成报告。")
    return DiscreteDistribution(mass, support, error, operations)


def _rank_from_samples(samples, actual):
    lower = float(np.mean(samples < actual))
    tied = float(np.mean(samples == actual))
    higher = float(np.mean(samples > actual))
    midrank = lower + 0.5 * tied
    error = math.sqrt(math.log(40) / (2 * len(samples)))
    return {"lower": lower, "tied": tied, "higher": higher, "midrank": midrank,
            "top_midrank": 1 - midrank, "midrank_confidence_interval": [max(0, midrank - error), min(1, midrank + error)]}


def _simulate(request: Request, samples: int, seed: int):
    integer(samples, "模拟样本数", minimum=1000, maximum=1_000_000)
    if samples * request.draws > 200_000_000:
        raise InputError("本次模拟超过2亿次总抽取预算，请减少样本数或抽数。")
    integer(seed, "随机种子", maximum=2 ** 64 - 1)
    raw = request.profile.raw
    rng = np.random.default_rng(seed)
    pity = np.full(samples, request.initial_pity, dtype=np.int16)
    drought = np.zeros(samples, dtype=np.int16)
    used = np.zeros(samples, dtype=bool)
    mask = np.zeros(samples, dtype=np.int8)
    shares = category_shares(raw)
    categories = tuple(shares)
    counts = {key: np.zeros(samples, dtype=np.int32) for key in categories}
    chances = np.array(_probabilities(raw, request.profile))
    cumulative = np.cumsum(list(shares.values()))
    cumulative[-1] = 1.0
    for pull in range(1, request.draws + 1):
        hit = rng.random(samples) < chances[pity]
        forced = (drought >= 150) & ~used if raw["selection"] == "drought_150_once" else np.zeros(samples, dtype=bool)
        milestone = np.zeros(samples, dtype=np.int8)
        if raw["selection"] == "milestones_150_300":
            if pull > 150:
                milestone[(mask & 1) == 0] = 1
            if pull > 300:
                milestone[((mask & 2) == 0) & (milestone == 0)] = 2
        uniform = rng.random(samples)
        choice = np.searchsorted(cumulative, uniform)
        if raw["selection"] == "milestones_dual_150_300":
            first = (pull > 150) & ((mask & 1) == 0)
            second = (pull > 300) & ((mask & 1) != 0) & ((mask & 2) == 0)
            choice = np.where(first, (uniform >= .5).astype(np.int8), choice)
            choice = np.where(second, np.where(mask >> 2 == 1, 1, 0), choice)
            mask |= np.where(hit & first, 1 | ((choice + 1) << 2), 0).astype(np.int8)
            mask |= np.where(hit & second, 2, 0).astype(np.int8)
        else:
            choice = np.where(forced | (milestone > 0), 0, choice)
        for index, category in enumerate(categories):
            counts[category] += hit & (choice == index)
        is_up = hit & (choice != categories.index("off"))
        if raw["hard"]:
            pity = np.where(hit, 0, pity + 1)
        if raw["selection"] == "drought_150_once":
            used |= forced & is_up
            drought = np.where(is_up | used, 0, drought + 1)
        mask |= np.where(hit, milestone, 0).astype(np.int8)
    return counts


def analyze_grouped(data: dict, *, method="exact", samples=50000, seed=None,
                    max_seconds=45, max_cells=16_000_000) -> dict:
    if method not in ("exact", "simulate"):
        raise InputError("method只能是exact或simulate。")
    request = Request.parse(data)
    validation = validate(request)
    budget = Budget(max_seconds, max_cells)
    raw = request.profile.raw
    units = request.weights.as_units()
    categories = tuple(category_shares(raw))
    actual_counts = {category: list(request.observations.values()).count(category) for category in categories}
    increments = {"weighted": tuple(units[key] for key in categories), "six_star_total": (1,) * len(categories),
                  "up": tuple(int(key in up_ids(raw)) for key in categories), "off": tuple(int(key == "off") for key in categories)}
    if len(up_ids(raw)) > 1:
        increments.update({key: tuple(int(category == key) for category in categories) for key in up_ids(raw)})
    actuals = {name: sum(value * actual_counts[category] for category, value in zip(categories, pair)) for name, pair in increments.items()}
    metrics = {}
    if method == "exact":
        steps, expected = _graph(request, budget)
        cached = {}
        for name, pair in increments.items():
            if pair not in cached:
                cached[pair] = _distribution(steps, {None: 0, **dict(zip(categories, pair))}, budget)
            distribution = cached[pair]
            unit = request.weights.unit if name == "weighted" else Fraction(1)
            actual = actuals[name] * unit
            mean = distribution.mean_units * float(unit)
            metrics[name] = {"actual_units": actuals[name], "unit": fraction_text(unit), "actual": fraction_text(actual),
                             "expected": mean, "difference_from_expected": float(actual) - mean,
                             "rank": distribution.rank(actuals[name]), "informative": bool(np.count_nonzero(distribution.support) > 1),
                             "distribution": distribution.as_dict()}
        computation = {"sampling_used": False, "elapsed_seconds": time.monotonic() - budget.start}
    elif method == "simulate":
        if request.draws * max(units.values()) > 2 ** 52:
            raise InputError("权重精度超出模拟整数评分范围，请简化权重小数位。")
        seed = int.from_bytes(__import__("os").urandom(8), "little") if seed is None else seed
        counts = _simulate(request, samples, seed)
        expected = {key: float(value.mean()) for key, value in counts.items()}
        for name, pair in increments.items():
            scores = sum(value * counts[key].astype(np.int64) for key, value in zip(categories, pair))
            keys, frequencies = np.unique(scores, return_counts=True)
            unit = request.weights.unit if name == "weighted" else Fraction(1)
            mean = float(np.mean(scores)) * float(unit)
            actual = actuals[name] * unit
            metrics[name] = {"actual_units": actuals[name], "unit": fraction_text(unit), "actual": fraction_text(actual),
                             "expected": mean, "difference_from_expected": float(actual) - mean,
                             "rank": _rank_from_samples(scores, actuals[name]), "informative": bool(len(keys) > 1),
                             "distribution": {"points": [[int(key), int(count) / samples] for key, count in zip(keys, frequencies)],
                                              "mass": 1.0, "mass_residual": 0.0, "arithmetic_error_bound": None}}
        computation = {"sampling_used": True, "samples": samples, "seed": seed, "generator": "numpy.PCG64",
                       "confidence_level": 0.95, "interval_method": "fixed_sample_Hoeffding_midrank",
                       "elapsed_seconds": time.monotonic() - budget.start}
    else:
        raise InputError("method只能是exact或simulate。")
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    result = {"schema_version": 2, "game_id": raw["game_id"], "game_name": raw["game_name"],
              "profile_name": raw["name"], "rule_snapshot_id": request.profile.id,
              "rule_snapshot": raw, "rule_sha256": hashlib.sha256(request.profile.raw_json.encode()).hexdigest(),
              "rule_source_type": raw["source_type"], "source_urls": raw["source_urls"],
              "input_snapshot": request.data, "input_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
              "method": "grouped_monte_carlo" if computation["sampling_used"] else "grouped_dynamic_programming_float64",
              "primary_metric": "weighted", "metric_labels": {"weighted": "分类加权综合评分", "six_star_total": f"{raw['rarity']}星总出货", "up": "UP合计出货", "off": "非UP出货",
                  **{key: f"{category_labels(raw)[key]}出货" for key in up_ids(raw) if key != "up"}},
              "metrics": metrics, "computation": computation, "ordinary_draws": request.draws,
              "record_validation": validation, "characters": [
                  {"id": category, "name": category_labels(raw)[category], "weight": request.weights.as_text()[category],
                   "actual": actual_counts[category], "expected": expected[category]} for category in categories],
              "rewards": [], "notes": [raw["note"], "这里只比较固定抽数下的UP／非UP随机出货；兑换、额外赠送及低稀有度结果不计分。"]}
    if raw.get("gift_at") and request.draws >= raw["gift_at"]:
        result["rewards"].append({"kind": "eligible_up_gift", "amount": 1, "note": "本期累计300次可额外领取一次当期限定干员，未加入随机出货评分。"})
    result["markdown"] = grouped_report(result)
    return result


def grouped_report(result: dict) -> str:
    metric = result["metrics"][result["primary_metric"]]
    rank = metric["rank"]
    lines = [f"# {result['game_name']}抽卡运气分析报告", "", f"模式：{result['profile_name']}",
             f"抽取次数：{result['ordinary_draws']}；记录以当期卡池第1抽为起点。", "",
             f"中间秩百分位：**{rank['midrank'] * 100:.6f}%**（越高表示评分越高）。",
             f"严格差于你：{rank['lower'] * 100:.6f}%；同分：{rank['tied'] * 100:.6f}%；严格好于你：{rank['higher'] * 100:.6f}%。", "",
             "| 指标 | 实际 | 同条件期望 | 百分位 |", "|---|---|---|---|"]
    for name, value in result["metrics"].items():
        lines.append(f"| {result['metric_labels'][name]} | {value['actual']} | {value['expected']:.8f} | {value['rank']['midrank'] * 100:.6f}% |")
    lines += ["", "## 规则与范围", "", *[f"- {note}" for note in result["notes"]], "",
              "兑换不会改变本报告的随机出货百分位；不要把兑换当作第200／300抽的随机结果。"]
    if result["rewards"]:
        lines += ["", *[reward["note"] for reward in result["rewards"]]]
    lines += ["", "## 计算信息", ""]
    calculation = result["computation"]
    if calculation["sampling_used"]:
        interval = rank["midrank_confidence_interval"]
        lines += [f"- NumPy固定样本模拟：{calculation['samples']}次，种子{calculation['seed']}。",
                  f"- 百分位95%置信范围（Hoeffding）：{interval[0] * 100:.6f}%—{interval[1] * 100:.6f}%。期望值为模拟估计。"]
    else:
        lines += ["- 有限状态动态规划，float64确定性求和；没有正态近似或丢弃尾部概率。",
                  f"- 主分布概率质量：{metric['distribution']['mass']:.15g}；舍入误差界：{metric['distribution']['arithmetic_error_bound']:.3g}。"]
    lines += [f"- 用时：{calculation['elapsed_seconds']:.3f}秒。",
              f"- 规则快照：{result['rule_snapshot_id']}；来源：{result['rule_source_type']}。",
              f"- 规则SHA-256：{result['rule_sha256']}。", f"- 输入SHA-256：{result['input_sha256']}。",
              "- 最终垫抽仅用于记录验证，不用于筛选比较群体。", "", "## 来源", "", *[f"- {url}" for url in result["source_urls"]], ""]
    return "\n".join(lines)
