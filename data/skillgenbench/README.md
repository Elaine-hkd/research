# SkillGenBench execution protocol

The fixed executor is **DSH + deepseek-v4-flash** with a **1800 second agent
budget** in `config/agents/skillgenbench-dsh.toml`. Set `THINGO_INTL_API_KEY` for
its configured API route. Model inference, tool calls and resource execution
share that agent deadline; image startup, preparation and verification have
separate framework limits. Individual tool calls retain a 120 second default.

There are exactly two arms: **BASELINE = with-skill**, **CONTROL = no-skill**.
Both receive the same public inputs, docs, tools and installed dependencies.
BASELINE exposes only the selected candidate in a frozen, local registry;
CONTROL exposes an empty registry. No live registry service is required. This
is the project's existing registry protocol over the per-trial DSH tool bridge.
It supports search/load/resource execution without access to other candidates.
This is a skill availability comparison, not a repository access ablation.

## Import and plan

From the research root with Python 3.12+ and project dependencies installed:

```bash
python -m datasets.skillgenbench_import data/skillgenbench --task-id PDFPlumber_gtb01 --task-id PDFPlumber_gtb02
python -m evaluation --dataset config/datasets/skillgenbench-docker.toml --environment config/environments/skillgenbench-docker.toml --agent config/agents/skillgenbench-dsh.toml --evaluation config/evaluation/skillgenbench-control.toml --name skillgenbench-control-plan --plan
```

The importer pins upstream revision
`4e23915c65f0f1e7c8bacea00feb33974d936ef9` (CC-BY-4.0), verifies Git/LFS object
hashes and reuses verified cached downloads. It **replaces** the index with the
selected tasks: include previous IDs to keep them. Omit `--task-id` to import
all published tasks; this adapter currently accepts only `light` tasks that do
not require a reference repository. Bulk assets and local skills are ignored by
Git. A plan does not start Docker or call a model, and is not a readiness check
for skill contents. Removing `--plan` executes paid model requests.

## Candidate rows and complete skill artifacts

Generate/download skills separately; this integration does not generate them.
Keep each candidate's complete directory, including scripts/references/assets,
under `skills/<skill_id>/`. Extend or duplicate an imported `index.json` row:

```json
{
  "id": "PDFPlumber_gtb01__candidate_a",
  "original_task_id": "PDFPlumber_gtb01",
  "skill_id": "candidate_a",
  "repo_slug": "pdfplumber"
}
```

Keep the imported row's source/evaluation/instruction/task TOML paths and other
fields. Distinct row IDs select distinct task/candidate pairs. `original_task_id`
identifies the upstream task; `skill_id` identifies the independently generated
candidate. The same candidate can serve several original tasks. Optional
`skill_sha256` pins the adapter's complete directory manifest hash. Without an
explicit candidate ID the adapter retains legacy task-ID/repository directory
fallbacks. Explicit IDs are recommended for reproducible experiments.

The loader snapshots candidate hashes, preparation verifies them again and
copies the full directory. A trial records file hashes and candidate identity;
a resume cannot silently change the content of an already locked candidate.
The local registry captures bytes before agent execution, so container writes
cannot change the registry response. Binary files are copied into the container;
the registry's resource-reading/execution transport accepts UTF-8 text only.

Run paired execution with `config/evaluation/skillgenbench-skill.toml`:

```bash
python -m evaluation --dataset config/datasets/skillgenbench-docker.toml --environment config/environments/skillgenbench-docker.toml --agent config/agents/skillgenbench-dsh.toml --evaluation config/evaluation/skillgenbench-skill.toml --name skillgenbench-candidates
```

`skillgenbench-baseline.toml` now means **with skill**, consistent with this
protocol; use `skillgenbench-control.toml` for the without-skill arm. Existing
OpenHands configuration is a legacy option, not the fixed executor here.
Reports retain machine conditions `with-skill`/`no-skill` and expose their
BASELINE/CONTROL labels, candidate/original-task identities and paired gain.
Repeated executions are independent trials, not generation candidates or
failed-task retries. Missing cost data remains unknown rather than zero.

## Environment and verification limits

The public release does not bundle original Git checkouts or its `light` image.
The local Python 3.11 Dockerfile pins pdfplumber for the two imported examples;
validate and pin dependencies before adding other tasks. These are local adapter
scores, not an official leaderboard reproduction. Public tasks are task-scoped;
a repository-wide reusable skill or held-out split is a separate protocol.

Only public material is staged before execution. Tests and ground truth are
uploaded after the agent stops. The adapter checks verifier artifacts rather
than treating a zero shell exit as success; malformed/missing verifier results
are execution errors, separate from a valid zero score. Do not expose evaluation
bundles or ground truth during skill generation.

At the pinned revision the two PDFPlumber verifier scripts contain literal NUL
bytes and cannot execute unmodified. Evaluation verifies their exact hashes and
escapes control bytes in a temporary copy, recording the compatibility patch in
metrics. Imported originals remain unchanged.
