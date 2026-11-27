"""Offline execution identity, statistics, and candidate freeze regression tests."""

import asyncio
import json

import pytest

from evaluation.artifacts import summarize
from evaluation.contracts import PreparedTask, Score, Task
from evaluation import runner
from harness.base import AgentResult


CONDITIONS = ["no-skill", "with-skill"]


def task(candidate="a", original="one", repo="repo", digest="hash-a"):
    return Task(f"{original}-{candidate}", "offline", {}, metadata={
        "original_task_id": original, "repo_slug": repo, "skill_id": candidate,
        "skill_sha256": digest,
    })


def row(candidate, condition, reward, repeat=1, **usage):
    return {
        "task_id": f"expanded-{condition}-{candidate}", "original_task_id": "one",
        "skill_id": candidate, "repo_slug": "repo", "repeat": repeat,
        "condition": condition, "reward": reward, "passed": reward == 1,
        "status": "completed", "errors": [], "agent": {"usage": usage},
        "stage_durations_sec": {"agent": usage.pop("agent_time", None)},
    }


def test_pair_original_identity_and_keep_candidates_separate():
    rows = [row("a", "no-skill", 0, total_tokens=100, cost_usd=0, agent_time=2),
            row("a", "with-skill", 1, total_tokens=130, cost_usd=0.4, agent_time=5),
            row("b", "no-skill", 1), row("b", "with-skill", 0),
            row("a", "no-skill", 1, repeat=2), row("a", "with-skill", 1, repeat=2)]
    summary = summarize(rows, CONDITIONS, 2, 2, task_definitions=[task(), task("b")])
    assert summary["original_task_count"] == 1
    assert summary["expanded_task_count"] == 2
    assert summary["condition_labels"] == {"with-skill": "BASELINE", "no-skill": "CONTROL"}
    pooled = summary["paired_skill_effect"]
    assert (pooled["scored_pairs"], pooled["mean_reward_delta"]) == (3, 0)
    assert (pooled["improved"], pooled["regressed"], pooled["tied"]) == (1, 1, 1)
    assert pooled["resource_deltas"]["total_tokens"]["mean"] == 30
    assert pooled["resource_deltas"]["total_tokens"]["count"] == 1
    assert pooled["resource_deltas"]["cost_usd"]["mean"] == 0.4
    assert pooled["resource_deltas"]["agent_time_sec"]["mean"] == 3
    assert summary["per_candidate"]["b"]["paired_skill_effect"]["regressed"] == 1
    assert summary["per_repo"]["repo"]["original_task_count"] == 1
    group = summary["per_candidate"]["a"]["groups"]["no-skill"]
    assert group["repeat_solve_rate"]["std"] == pytest.approx(2 ** -0.5)
    assert group["resources"]["cost_usd"]["count"] == 1


def test_missing_measurements_and_partial_subgroup_denominators():
    rows = [row("a", "no-skill", None), row("a", "with-skill", 1)]
    summary = summarize(rows, CONDITIONS, 2, 2, task_definitions=[task(), task("b")])
    assert summary["per_candidate"]["b"]["groups"]["with-skill"]["planned"] == 2
    assert summary["per_candidate"]["b"]["groups"]["with-skill"]["missing"] == 2
    effect = summary["paired_skill_effect"]
    assert effect["scored_pairs"] == 0
    assert effect["mean_reward_delta"] is None
    for distribution in effect["resource_deltas"].values():
        assert distribution["count"] == 0
        assert distribution["mean"] is None
        assert distribution["total"] is None


def test_resource_call_counts_require_observed_measurements():
    control = row("a", "no-skill", 0, model_calls=3)
    control["agent"]["tool_calls"] = 0
    skill = row("a", "with-skill", 1, accounting={
        "calls": 5, "unpriced_calls": 0, "estimated_totals": {"USD": "0.25"}})
    skill["agent"]["tool_calls"] = 2
    effect = summarize([control, skill], CONDITIONS, 1, 1)["paired_skill_effect"]
    assert effect["resource_deltas"]["tool_calls"]["mean"] == 2
    assert effect["resource_deltas"]["model_calls"]["mean"] == 2
    assert effect["resource_deltas"]["cost_usd"]["count"] == 0


def test_legacy_pairing_and_original_task_count():
    rows = [row(None, "no-skill", 0), row(None, "with-skill", 1)]
    for item in rows:
        item.pop("original_task_id")
        item["task_id"] = "same"
    summary = summarize(rows, CONDITIONS, 7, 1)
    assert summary["original_task_count"] == 7
    assert summary["paired_skill_effect"]["scored_pairs"] == 1
    assert summary["paired_skill_effect"]["mean_reward_delta"] == 1


def test_resume_reconciles_task_info_even_without_lock(tmp_path):
    candidate = task()
    path = tmp_path / "attempts" / "old" / "attempt" / "task-info.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"task_id": candidate.id, **candidate.metadata,
                                "skill_catalog": [{"skill_id": "a", "sha256": "hash-old"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="Candidate skill hash changed"):
        runner._candidate_locks(tmp_path, [candidate], resume=True)


def test_freeze_is_per_repo_and_does_not_restrict_other_datasets():
    locks = {}
    identity = {"skill_id": "a", "repo_slug": "first"}
    runner._freeze_candidate(locks, identity, [{"skill_id": "a", "sha256": "one"}])
    runner._freeze_candidate(locks, {**identity, "repo_slug": "second"}, [{"skill_id": "a", "sha256": "two"}])
    with pytest.raises(ValueError, match="Candidate skill hash changed"):
        runner._freeze_candidate(locks, identity, [{"skill_id": "a", "sha256": "two"}])
    runner._freeze_candidate(locks, {}, [{"name": "a", "sha256": "different"}])
    assert len(locks) == 2


@pytest.mark.parametrize("catalog_hash,expected_agents", [("hash-a", 2), ("hash-changed", 1)])
def test_runner_persists_metadata_and_rejects_changed_hash_before_agent(
        tmp_path, monkeypatch, catalog_hash, expected_agents):
    candidate = task()
    config = {
        "output_dir": str(tmp_path), "name": "offline", "conditions": CONDITIONS,
        "repeats": 1, "pass_threshold": 1,
        "dataset": {"loader": "datasets.fake:load", "index": "offline"},
        "agent": {"runner": "harness.fake:run"}, "environment": {},
        "evaluator": {}, "model": {"model": "offline", "api_key_env": "OFFLINE_TEST_KEY"},
    }
    monkeypatch.setenv("OFFLINE_TEST_KEY", "unused-offline")
    monkeypatch.setattr(runner, "load_run", lambda *args, **kwargs: ([candidate], None, {}))
    received = []
    environments = []

    class Environment:
        async def start(self):
            pass

        async def destroy(self):
            pass

    def environment(*args, **kwargs):
        environments.append(True)
        return Environment()

    def prepare(task, destination, condition):
        destination.mkdir()
        return PreparedTask(destination, skill_catalog=([] if condition == "no-skill" else [
            {"skill_id": "a", "sha256": catalog_hash}]))

    async def agent(**kwargs):
        received.append(kwargs["metadata"])
        return AgentResult("offline", "done", usage={"total_tokens": 0})

    async def evaluate(*args):
        return Score(1)

    monkeypatch.setattr(runner, "run_harness", agent)
    output = asyncio.run(runner.run_evaluation(config, tasks=[candidate], prepare_task=prepare,
                                               run_agent=agent, evaluate=evaluate,
                                               create_environment=environment))
    assert len(received) == len(environments) == expected_agents
    lines = (output / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["original_task_id"] == "one" for line in lines)
    assert received[0]["original_task_id"] == "one"
    assert received[0]["repo_slug"] == "repo"
    assert received[0]["skill_id"] == "a"
    assert received[0]["skill_sha256"] == "hash-a"
    assert received[0]["condition_label"] == "CONTROL"
    with_skill = json.loads((output / "trials" / f"{candidate.id}__with-skill__001" / "result.json").read_text())
    if expected_agents == 1:
        assert with_skill["status"] == "error"
        assert with_skill["errors"][0]["stage"] == "prepare"
        assert "Candidate skill hash changed" in with_skill["errors"][0]["message"]
    else:
        assert with_skill["status"] == "completed"
        assert with_skill["skill_hashes"] == {"a": "hash-a"}
        assert received[1]["skill_hashes"] == {"a": "hash-a"}
    control = json.loads((output / "trials" / f"{candidate.id}__no-skill__001" / "result.json").read_text())
    assert control["skill_id"] == "a"
    assert control["original_task_id"] == "one"
    assert json.loads((output / "candidate-lock.json").read_text()) == {'["repo", "a"]': "hash-a"}
