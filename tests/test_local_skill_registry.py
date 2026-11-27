from pathlib import Path

import pytest
import asyncio
import json
from types import SimpleNamespace

from tools.dsh.bridge import ToolBridge

from tools.local_registry import FrozenSkillRegistry


def test_frozen_candidate_isolation_and_resources(tmp_path: Path):
    root = tmp_path / "skills"
    for name in ("candidate-a", "candidate-b"):
        directory = root / name
        (directory / "scripts").mkdir(parents=True)
        (directory / "SKILL.md").write_text("Reusable PDF extraction", encoding="utf-8")
        (directory / "scripts/run.py").write_text("print('original')", encoding="utf-8")
    registry = FrozenSkillRegistry(root, allowed_skills=["candidate-a"])
    (root / "candidate-a/scripts/run.py").write_text("changed", encoding="utf-8")
    assert registry.request("/search_skills", {"query": "PDF"})["count"] == 1
    assert registry.load_skill("candidate-a")["resources"] == ["scripts/run.py"]
    assert registry.fetch_files("candidate-a", "scripts/run.py")["scripts/run.py"] == "print('original')"
    with pytest.raises(ValueError):
        registry.load_skill("candidate-b")
    with pytest.raises(ValueError):
        registry.load_resource("candidate-a", "../candidate-b/SKILL.md")
    with pytest.raises(ValueError):
        registry.load_resource("candidate-a", "scripts\\run.py")
    assert registry.request("/search_skills", {"exposed_skills": ["candidate-b"]})["count"] == 0


def test_dsh_bridge_uses_frozen_registry(tmp_path: Path):
    directory = tmp_path / "a"
    directory.mkdir()
    (directory / "SKILL.md").write_text("PDF helper", encoding="utf-8")
    registry = FrozenSkillRegistry(tmp_path, allowed_skills=["a"])
    operations = SimpleNamespace(environment=SimpleNamespace(executor=SimpleNamespace(registry=registry)))
    bridge = ToolBridge(operations, ["search_skills", "load_skill"])
    found = asyncio.run(bridge._call("search_skills", {"query": "PDF"}))
    assert json.loads(found.text)["skills"][0]["name"] == "a"
    loaded = asyncio.run(bridge._call("load_skill", {"name": "a"}))
    assert json.loads(loaded.text)["skill"]["content"] == "PDF helper"


def test_control_registry_never_reads_disk(tmp_path: Path):
    registry = FrozenSkillRegistry(tmp_path / "absent", allowed_skills=[])
    assert registry.request("/search_skills", {}) == {"count": 0, "skills": []}
    with pytest.raises(ValueError):
        registry.load_skill("any")
