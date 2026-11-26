from __future__ import annotations


def _cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _percent(value: float) -> str:
    return f"{100 * value:.6f}%"


def markdown_report(result: dict) -> str:
    primary = result["metrics"][result["primary_metric"]]
    rank = primary["rank"]
    titles = {"weighted": "逐角色综合评分", "six_star_total": "六星总出货", "up": "当期UP获取", "off": "非UP获取情况"}
    lines = ["# 终末地抽卡运气分析报告", "", f"主指标：**{titles[result['primary_metric']]}**", "",
             f"中间秩百分位：**{_percent(rank['midrank'])}**；前{_percent(rank['top_midrank'])}（中间秩）。", "",
             f"严格差于你：{_percent(rank['lower'])}；同分：{_percent(rank['tied'])}；严格好于你：{_percent(rank['higher'])}。", "",
             f"展示分档：{primary['display_band']}。分档是产品展示标准。", "",
             f"普通寻访：{result['ordinary_draws']}次；独立加急：{result['expedited_draws']}次。", "",
             "| 评价维度 | 实际 | 同条件期望 | 差值 | 中间秩百分位 |", "|---|---|---|---|---|"]
    for name, metric in result["metrics"].items():
        lines.append(f"| {titles[name]} | {metric['actual']} | {metric['expected']:.8f} | "
                     f"{metric['difference_from_expected']:+.8f} | {_percent(metric['rank']['midrank'])} |")
    lines.extend(["", "## 逐角色结果", "", "| 角色 | 权重 | 普通出货 | 加急出货 | 数量期望 | 与期望差 |",
                  "|---|---|---|---|---|---|"])
    for character in result["characters"]:
        lines.append(f"| {_cell(character['name'])} | {character['weight']} | {character['actual_by_source']['normal']} | "
                     f"{character['actual_by_source']['expedited']} | {character['expected']:.8f} | "
                     f"{character['difference_from_expected']:+.8f} |")
    reward_names = {"expedited_granted": "获得加急抽取机会", "intelligence_book": "获得下一期情报书",
                    "up_token": "获得当期UP信物", "book_converted": "转换下一期普通凭证"}
    lines.extend(["", "## 独立奖励", ""])
    if result["rewards"]:
        for reward in result["rewards"]:
            target = f"，目标{_cell(reward['target_banner_id'])}" if reward["target_banner_id"] else ""
            lines.append(f"- {_cell(reward['banner_id'])}：{reward_names[reward['kind']]} ×{reward['amount']}{target}。")
    else:
        lines.append("本计划没有新增累计奖励。")
    lines.extend(["", "信物与未来凭证单独记账，未加入随机角色出货评分。", ""])
    first = result["normal_first_up"]
    if first:
        lines.extend(["## 本计划首次普通UP", "",
                      f"计划结束仍未获得普通UP的概率：{_percent(first['right_censored_probability'])}。"])
        if first["expected_normal_draws"] is not None:
            lines.append(f"首次普通UP期望：{first['expected_normal_draws']:.8f}抽。")
        else:
            lines.append(f"截至{first['normal_horizon']}普通抽的截尾等待期望：{first['restricted_mean_normal_draws']:.8f}抽；"
                         "未出货部分保留为右删失。")
        lines.extend(["", "加急UP不完成普通120保障。", ""])
    distribution = primary["distribution"]
    lines.extend(["## 计算信息", ""])
    if result["computation"]["sampling_used"]:
        computation = result["computation"]
        interval = rank["midrank_confidence_interval"]
        lines.extend([
            f"- 方法：NumPy分批蒙特卡洛；有效样本{computation['samples']}；用时{computation['elapsed_seconds']:.3f}秒。",
            f"- 百分位置信范围：{_percent(interval[0])}—{_percent(interval[1])}，采用允许提前停止的置信序列。",
            f"- 同时置信水平：{computation['confidence_level_simultaneous'] * 100:g}%；所有期望值为模拟估计。",
            f"- 随机种子：{computation['seed']}；生成器：{computation['generator']}；停止原因：{computation['stop_reason']}。",
        ])
    else:
        lines.extend([
            f"- 方法：有限状态动态规划，float64确定性求和；用时{result['computation']['elapsed_seconds']:.3f}秒。",
            f"- 主分布质量：{distribution['mass']:.15g}；概率质量残差：{distribution['mass_residual']:.3g}。",
            f"- 概率绝对舍入误差界：{distribution['arithmetic_error_bound']:.3g}；本次没有抽样置信区间。",
        ])
    lines.extend([
        f"- 记录校验：{result['record_validation']['mode']}，存在{result['record_validation']['possible_final_states']}种合法最终状态。",
        "- 用户最终垫抽只参与记录校验，未筛选比较群体。",
        f"- 规则：`{result['rule_snapshot_id']}`；来源：{_cell(result['rule_source_type'])}。",
        f"- 规则SHA-256：`{result['rule_sha256']}`。",
        f"- 输入SHA-256：`{result['input_sha256']}`；引擎版本：{result['engine_version']}。", ""])
    if result["scope"]["demo_catalog"]:
        lines.append("此输入包含明确标记的示例名单，用于演示；不能当作真实历史卡池目录。")
        lines.append("")
    if rank["zero_higher_upper_bound"] is not None and not rank["higher_structurally_zero"]:
        meaning = "模拟中尚未观测到更好结果" if result["computation"]["sampling_used"] else "严格超越概率低于浮点分辨率"
        lines.append(f"{meaning}，给出的保守上界为{rank['zero_higher_upper_bound']:.3g}，没有判定真实概率为0。")
    return "\n".join(lines).rstrip() + "\n"
