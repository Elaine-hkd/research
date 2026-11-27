"""Read-only, in-memory skill registry scoped to one prepared trial.

Implements the existing registry protocol without a live mutable HTTP server.
Files are captured before the agent starts; container writes cannot alter them.
"""

from pathlib import Path, PurePosixPath, PureWindowsPath

from environment.executor.base import ExecutionError


def _relative(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Resource path must be a nonempty string")
    if ("\\" in value or "\x00" in value or ":" in value
            or PureWindowsPath(value).drive or PurePosixPath(value).is_absolute()
            or any(p in {"", ".", ".."} for p in value.split("/"))):
        raise ValueError(f"Unsafe resource path: {value!r}")
    return value


class FrozenSkillRegistry:
    """Only explicitly allowed directory names can be searched or loaded."""

    def __init__(self, skills_dir: Path, *, allowed_skills):
        self.allowed = frozenset(allowed_skills)
        self._files: dict[str, dict[str, bytes]] = {}
        root = Path(skills_dir)
        for name in sorted(self.allowed):
            if _relative(name) != name or "/" in name:
                raise ValueError("Skill name must be one directory component")
            directory = root / name
            if directory.is_symlink() or not directory.is_dir():
                raise ValueError(f"Missing skill snapshot: {name}")
            files = {}
            for path in sorted(directory.rglob("*")):
                if path.is_symlink():
                    raise ValueError(f"Symlink in skill snapshot: {path}")
                if path.is_file():
                    relative = _relative(path.relative_to(directory).as_posix())
                    files[relative] = path.read_bytes()
            if "SKILL.md" not in files:
                raise ValueError(f"Missing SKILL.md: {name}")
            files["SKILL.md"].decode("utf-8")
            self._files[name] = files

    def _get(self, name):
        if name not in self.allowed:
            raise ValueError(f"Unknown or unexposed skill: {name!r}")
        return self._files[name]

    def load_skill(self, skill_name):
        files = self._get(skill_name)
        content = files["SKILL.md"].decode("utf-8")
        return {"name": skill_name, "description": "Frozen evaluation candidate",
                "content": content,
                "resources": sorted(p for p in files if p != "SKILL.md")}

    def load_resource(self, skill_name, relative_path):
        files = self._get(skill_name)
        path = _relative(relative_path)
        if path not in files or path == "SKILL.md":
            raise ValueError(f"Unknown resource: {relative_path!r}")
        try:
            return files[path].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExecutionError("Registry resource API supports UTF-8 text only") from exc

    def fetch_files(self, skill_name, entrypoint):
        files = self._get(skill_name)
        path = _relative(entrypoint)
        if path == "SKILL.md" or path not in files:
            raise ValueError(f"Unknown executable resource: {entrypoint!r}")
        try:
            return {name: data.decode("utf-8") for name, data in files.items()}
        except UnicodeDecodeError as exc:
            raise ExecutionError("Resource executor transport supports UTF-8 text only") from exc

    def request(self, endpoint, params):
        if endpoint == "/search_skills":
            # Caller-provided exposed_skills can only narrow visibility.
            requested = params.get("exposed_skills")
            visible = self.allowed if requested is None else self.allowed.intersection(requested)
            query = str(params.get("query", "")).casefold()
            skills = [{"name": name, "description": "Frozen evaluation candidate"}
                      for name in sorted(visible)
                      if not query or query in name.casefold()
                      or query in self._files[name]["SKILL.md"].decode("utf-8").casefold()]
            return {"count": len(skills), "skills": skills}
        name = params.get("skill_name")
        if endpoint == "/load_skill":
            return {"skill": self.load_skill(name)}
        if endpoint == "/load_resource":
            relative = params.get("relative_path")
            return {"success": True, "error": None, "skill_name": name,
                    "relative_path": relative,
                    "content": self.load_resource(name, relative)}
        raise ValueError(f"Unsupported registry endpoint: {endpoint!r}")
