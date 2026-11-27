"""增量写入 JSON 产物，并明确统计汇总的分母。"""

from collections import Counter
import json
import math
from pathlib import Path
from statistics import mean, stdev

from agent_session_analyzer.outcomes import trial_failure_type

from utils.json_io import redact, write_json


def write_results(path: Path, rows: list[dict]) -> None:
    """原子替换当前试验结果索引，重跑不会追加同一试验的重复记录。"""
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    temporary.replace(path)


def _distribution(values) -> dict:
    values = list(values)
    return {
        "count": len(values),
        "total": sum(values) if values else None,
        "mean": mean(values) if values else None,
        # Sample standard deviation needs at least two observations.
        "std": stdev(values) if len(values) > 1 else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
    }


def _number(value):
    return value if (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(value)) else None


def _resources(row: dict) -> dict:
    usage = (row.get("agent") or {}).get("usage") or {}
    cost = _number(usage.get("cost_usd"))
    accounting = usage.get("accounting") or {}
    # Never report a partially priced ledger as a complete cost.
    if cost is None and accounting.get("calls", 0) and accounting.get("unpriced_calls") == 0:
        usd = (accounting.get("estimated_totals") or {}).get("USD")
        try:
            cost = _number(float(usd)) if usd is not None else None
        except (TypeError, ValueError):
            pass
    return {
        **{name: _number(usage.get(name))
           for name in ("input_tokens", "output_tokens", "total_tokens")},
        "cost_usd": cost,
        "tool_calls": _number((row.get("agent") or {}).get("tool_calls")),
        "model_calls": _number(usage.get("model_calls", accounting.get("calls"))),
        "agent_time_sec": _number((row.get("stage_durations_sec") or {}).get("agent")),
    }


def _summarize_stage_durations(rows: list[dict]) -> dict:
    durations_by_stage = {}
    for row in rows:
        for stage, duration in (row.get("stage_durations_sec") or {}).items():
            durations = durations_by_stage.setdefault(stage, [])
            if duration is not None:
                durations.append(duration)
    return {stage: _distribution(durations) for stage, durations in durations_by_stage.items()}


def _identity(row: dict) -> tuple:
    # The control carries the candidate identity even though no skill is mounted.
    return (row.get("original_task_id", row["task_id"]), row["repeat"],
            row.get("repo_slug"), row.get("skill_id"))


def _paired_effect(rows: list[dict]) -> dict:
    paired = {}
    for row in rows:
        if row["condition"] in {"with-skill", "no-skill"}:
            key = _identity(row)
            pair = paired.setdefault(key, {})
            if row["condition"] in pair:
                raise ValueError(f"Duplicate paired trial identity: {key}, {row['condition']}")
            pair[row["condition"]] = row
    complete = [pair for pair in paired.values() if {"with-skill", "no-skill"} <= pair.keys()]
    deltas = [pair["with-skill"]["reward"] - pair["no-skill"]["reward"]
              for pair in complete if pair["with-skill"]["reward"] is not None
              and pair["no-skill"]["reward"] is not None]
    resource_deltas = {name: [] for name in _resources({})}
    for pair in complete:
        skill, control = _resources(pair["with-skill"]), _resources(pair["no-skill"])
        for name, values in resource_deltas.items():
            if skill[name] is not None and control[name] is not None:
                values.append(skill[name] - control[name])
    return {
        "scored_pairs": len(deltas),
        "mean_reward_delta": mean(deltas) if deltas else None,
        "improved": sum(delta > 0 for delta in deltas),
        "regressed": sum(delta < 0 for delta in deltas),
        "tied": sum(delta == 0 for delta in deltas),
        "reward_delta": _distribution(deltas),
        "resource_deltas": {name: _distribution(values) for name, values in resource_deltas.items()},
    }


def _groups(rows, conditions, tasks, repeats):
    groups = {}
    expected = tasks * repeats
    for condition in conditions:
        selected = [row for row in rows if row["condition"] == condition]
        scored = [row for row in selected if row["reward"] is not None]
        passed = sum(row["passed"] is True for row in scored)
        by_repeat = []
        for repeat in range(1, repeats + 1):
            observed = [row for row in selected if row["repeat"] == repeat]
            rewarded = [row for row in observed if row["reward"] is not None]
            solved = sum(row["passed"] is True for row in rewarded)
            by_repeat.append({
                "repeat": repeat, "recorded": len(observed), "scored": len(rewarded),
                "passed": solved, "solve_rate_all": solved / tasks if tasks else None,
                "mean_reward_scored": mean(row["reward"] for row in rewarded) if rewarded else None,
            })
        resources = [_resources(row) for row in selected]
        groups[condition] = {
            "planned": expected,
            "recorded": len(selected),
            "scored": len(scored),
            "missing": expected - len(selected),
            "statuses": dict(Counter(row["status"] for row in selected)),
            "failure_types": dict(Counter(kind for row in selected
                                          if (kind := trial_failure_type(row)) is not None)),
            "coverage": len(scored) / expected if expected else None,
            "passed": passed,
            "solve_rate_all": passed / expected if expected else None,
            "solve_rate_scored": passed / len(scored) if scored else None,
            "mean_reward_scored": mean(row["reward"] for row in scored) if scored else None,
            "stage_durations_sec": _summarize_stage_durations(selected),
            "resources": {name: _distribution(item[name] for item in resources if item[name] is not None)
                          for name in _resources({})},
            "repeats": by_repeat,
            "repeat_solve_rate": _distribution(item["solve_rate_all"] for item in by_repeat
                                                if item["solve_rate_all"] is not None),
            "repeat_mean_reward": _distribution(item["mean_reward_scored"] for item in by_repeat
                                                 if item["mean_reward_scored"] is not None),
        }
    return groups


def summarize(rows: list[dict], conditions: list[str], tasks: int, repeats: int,
              *, task_definitions=None) -> dict:
    """Keep pooled denominators in trial units; count unique original tasks separately.

    task_definitions includes unrecorded expanded tasks, so subgroup planned counts
    remain correct in partial runs. Legacy callers can omit it.
    """
    if task_definitions is not None:
        identities = [{"task_id": task.id, **task.metadata,
                       "original_task_id": task.metadata.get("original_task_id", task.id)}
                      for task in task_definitions]
    else:
        identities = list({row["task_id"]: row for row in rows}.values())
    original_count = len({item.get("original_task_id", item["task_id"]) for item in identities})
    if task_definitions is None and not any("original_task_id" in row for row in rows):
        original_count = tasks
    result = {
        "schema_version": 1,
        "original_task_count": original_count,
        "expanded_task_count": tasks,
        "condition_labels": {condition: {"with-skill": "BASELINE", "no-skill": "CONTROL"}[condition]
                             for condition in conditions if condition in {"with-skill", "no-skill"}},
        "stage_durations_sec": _summarize_stage_durations(rows),
        "groups": _groups(rows, conditions, tasks, repeats),
        "paired_skill_effect": _paired_effect(rows),
    }
    for field, name in (("skill_id", "per_candidate"), ("repo_slug", "per_repo")):
        subgroups = {}
        for value in sorted({item.get(field) for item in identities if item.get(field) is not None}):
            selected = [row for row in rows if row.get(field) == value]
            definitions = [item for item in identities if item.get(field) == value]
            count = len({item["task_id"] for item in definitions})
            subgroups[value] = {
                "original_task_count": len({item.get("original_task_id", item["task_id"])
                                             for item in definitions}),
                "expanded_task_count": count,
                "groups": _groups(selected, conditions, count, repeats),
                "paired_skill_effect": _paired_effect(selected),
            }
        result[name] = subgroups
    return result
