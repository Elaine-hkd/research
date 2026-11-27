"""Mechanical checks for the SKILL.md authoring standard v1.

Usage:
    python _check_skills.py [ROOT]

Checks the rules that a script can decide (see _AUTHORING_STANDARD.md 三、验收清单):
    1. frontmatter keys, name == directory name, kebab-case
    2. description length, _zh / _en non-empty
    3. every ```python block compiles
    4. no task-condition leakage (absolute paths, task ids, benchmark paths)
    5. line count / block count / exactly one H1
    6. SRC and OUT are assigned before use

Exit code 0 when every skill passes, 1 otherwise.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REQUIRED_KEYS = ("name", "description", "description_zh", "description_en", "agent_created")
KEBAB = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
H1 = re.compile(r"^# (?!#)(\S.*)$", re.M)
PY_BLOCK = re.compile(r"```python[ \t]*\r?\n(.*?)```", re.S)
PLACEHOLDER_USE = re.compile(r"\b(?:SRC|OUT)\b")
PLACEHOLDER_DEF = re.compile(r"^\s*(?:SRC|OUT)\s*=", re.M)

BANNED = (
    # A drive letter needs a real boundary: `https://` must not look like `s:/`.
    (re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|/c/Users|/home/[a-z]|Desktop[\\/]"), "绝对路径"),
    (re.compile(r"\b[A-Z][A-Za-z0-9]*_(?:gen|gtb)\d{2}\b"), "任务 ID"),
    # 本批还有 `Stegano_02` / `PDFPlumber_01` 这种不带 gen/gtb 的写法。
    (re.compile(r"\b[A-Z][A-Za-z0-9]*_\d{2}\b"), "任务 ID"),
    (re.compile(r"data_source/|skill_evaluation/|logs/exp"), "benchmark 内部路径"),
)

DESC = (200, 400)
LINES = (50, 160)
BLOCKS = (1, 6)


def split_front_matter(text: str):
    """Return (dict, body) or ({}, text) when there is no front matter."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            fields = {}
            for raw in lines[1:index]:
                if ":" not in raw or raw.lstrip().startswith("#"):
                    continue
                key, value = raw.split(":", 1)
                fields[key.strip()] = value.strip().strip('"').strip("'")
            return fields, "\n".join(lines[index + 1:])
    return {}, text


def strip_code(text: str) -> str:
    """Blank out fenced blocks so `# 注释` inside code is not counted as a heading."""
    return re.sub(r"```.*?```", "", text, flags=re.S)


def check(skill: Path) -> list[str]:
    problems: list[str] = []
    text = skill.read_text(encoding="utf-8")
    fields, body = split_front_matter(text)

    if not fields:
        problems.append("frontmatter: 缺少或未闭合")
    for key in REQUIRED_KEYS:
        if not fields.get(key):
            problems.append(f"frontmatter: 缺少 {key}")

    name = fields.get("name", "")
    if name and name != skill.parent.name:
        problems.append(f"frontmatter: name={name!r} 与目录名 {skill.parent.name!r} 不一致")
    if name and not KEBAB.match(name):
        problems.append(f"frontmatter: name={name!r} 不是 kebab-case")

    description = fields.get("description", "")
    if description and not DESC[0] <= len(description) <= DESC[1]:
        problems.append(f"frontmatter: description 长度 {len(description)}，应在 {DESC[0]}–{DESC[1]}")

    blocks = PY_BLOCK.findall(text)
    if not BLOCKS[0] <= len(blocks) <= BLOCKS[1]:
        problems.append(f"结构: Python 块 {len(blocks)} 个，应在 {BLOCKS[0]}–{BLOCKS[1]}")
    for index, block in enumerate(blocks):
        try:
            compile(block, f"{skill}#block{index}", "exec")
        except SyntaxError as error:
            problems.append(f"代码块 {index + 1}: 语法错误 line {error.lineno}: {error.msg}")

    code_text = "\n".join(blocks)
    if PLACEHOLDER_USE.search(code_text) and not PLACEHOLDER_DEF.search(code_text):
        problems.append("代码块: 使用了 SRC/OUT 但没有赋值语句")

    count = len(text.splitlines())
    if not LINES[0] <= count <= LINES[1]:
        problems.append(f"篇幅: {count} 行，应在 {LINES[0]}–{LINES[1]}")

    headings = H1.findall(strip_code(text))
    if len(headings) != 1:
        problems.append(f"结构: H1 有 {len(headings)} 个，应为 1")

    for pattern, label in BANNED:
        for match in pattern.finditer(text):
            snippet = text[max(0, match.start() - 20):match.end() + 20].replace("\n", " ")
            problems.append(f"泄漏({label}): …{snippet}…")
            break

    del body  # body is unused for now; kept for future prose checks
    return problems


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent
    skills = sorted(path for path in root.glob("*/SKILL.md"))
    if not skills:
        print(f"未找到技能：{root}")
        return 1

    failed = 0
    for skill in skills:
        problems = check(skill)
        status = "FAIL" if problems else "OK  "
        print(f"[{status}] {skill.parent.name}")
        for problem in problems:
            print(f"        - {problem}")
        failed += bool(problems)

    print(f"\n{len(skills) - failed}/{len(skills)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
