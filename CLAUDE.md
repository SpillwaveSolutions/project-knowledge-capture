# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Ask with a decision card

Whenever you need anything from the user (a question, an approval, a merge, a restart, a choice, any "needs you" item),
ask with a decision card. This is the default in every session. The user runs many projects at once and should be able to
see what you need and answer it with one tap.

- **Use the card tool you have.** In a project thread that is `request_decision`. In a Claude Code session it is
  `AskUserQuestion`. In another agent, use its multiple-choice question tool.
- **Never leave the ask in plain text.** Do not end a turn with "let me know", "waiting on you", or an open-ended
  question, and never ask the user to type a reply such as "go" or "1".
- **Write the card so it makes sense on its own.** Ask one question that names the thing to decide. Give two to four
  options, say in one sentence what happens with each, and mark the one you recommend. Leave URLs out of the options.
- **Turn an open-ended question into choices.** Work out the most likely answers yourself and offer those.
- **Post the card as soon as you know you need the answer.** Keep working on the recommended option while you wait,
  unless that step cannot be undone.
- **Ask once.** Do not repeat the question in a message next to the card.
- **If the choice is small and easy to undo, do not ask.** Do it and say what you did.

If you cannot post a card (a Remote Control session, a subagent, a headless run), do not ask the user in text. Give the
question, the options, and your recommendation to the thread or agent that manages you. The thread that will act on the
answer posts the card. If nothing manages you, end with the same question as a short numbered list, recommended option first.

## What this is

**PKC** is a *plugin*, not an app. It ships skills, slash commands, an agent, hooks, and Python scripts that capture meetings/experiments/discoveries/decisions and materialize WikiTicket work into an [OKF](https://github.com/SpillwaveSolutions/okf-plugin) knowledge graph (plain Markdown + YAML frontmatter).

One tree, two hosts: Claude Code (`.claude-plugin/`) and Grok Build (`.grok-plugin/`, zero-config Claude compatibility). **Never diverge the packaging.**

## Commands

```bash
python3 tests/test_pkc.py                    # main unittest module; runs the whole module
python3 -m unittest discover -s tests -p test_pkc.py -k TestSlugify
python3 -m unittest discover -s tests -p test_pkc.py -k TestSlugify.test_basic
npm test                                     # main, isolation, concept schema and source recall suites
npm run typecheck                            # py_compile over every script
npm run validate                             # pkc_validate on sample-knowledge
npm run doctor                               # pkc_doctor on sample-knowledge
npm run dev                                  # docs preview server on :8080
```

There is no build step and no lint config. `npm run typecheck` and CI both `py_compile scripts/pkc_*.py`, so a new script is covered the moment it lands. (Both used to hard-code the list; the CI copy had silently drifted five scripts behind since 0.4.0.)

CI (`.github/workflows/ci.yml`) is the real spec: it runs the suite, compiles scripts, validates + doctors `sample-knowledge`, asserts the golden pack shape (`node_count>=5`, tiny `<=8` nodes / 1 hop, mermaid emits `flowchart`), exercises search/digest/release-notes/thread/ADR fixtures, and asserts re-running `pkc_materialize.py` on the same fold reports **`0 created`**. Reproduce a CI failure by running that step's command verbatim.

## Architecture

### Zero dependencies, on purpose

`scripts/pkc_common.py` hand-rolls `_parse_simple_yaml` / `dump_frontmatter` so the plugin runs on bare `python3` in any host. **Do not add PyYAML or any pip dependency.** If frontmatter needs a construct the mini-parser can't handle, extend the parser — or avoid the construct.

Ripgrep is an optional accelerator (`find_rg()` / `PKC_RG_PATH`; an unusable override fails closed, it never falls through to `PATH`). Search and pack must keep working when `rg` is absent. Never install packages from a hook; `/pkc-setup` is consent-gated (`--yes`).

The SQLite/FTS5 index (`scripts/pkc_index.py`, `knowledge/.pkc/index.sqlite`) is the next rung. Git + Markdown stays source of truth; the file is gitignored and self-heals via mtime+size on every reader. `PKC_NO_INDEX=1` or `--no-index` falls through to rg then scan. Do not copy DEKC's JSON `.index/`.

### Every script shares the same shape

`--repo <path>` (default `.`) plus optional `--bundle <name-or-path>`, resolved by `resolve_knowledge_root()`:

1. explicit `--bundle` (absolute, or relative to repo)
2. `.pkc/config.yml` → `pkc.knowledge_root` (also read from `.work/config.yml`)
3. first of `knowledge/`, `sample-knowledge/`, `.okf/` that contains `index.md`

Most scripts also take `--json` for machine-readable output — that's how CI asserts on them. Prefer adding `--json` to new scripts over parsing prose.

### One write path

All concept writes go through `write_concept()` in `pkc_common.py`. It owns the invariants that everything else assumes:

- **Merge** — existing frontmatter is preserved and updated key-by-key, never clobbered.
- **`truth_state` barrier** — a file marked `snapshot` / `superseded` / `archived` is *refused* by a `current` write unless `force: true` is passed in the frontmatter dict. It returns `refused`, not `skipped`: a rejected write must be distinguishable from a no-op.
- **Return code** — `"created" | "updated" | "skipped" | "exists" | "refused"`. Identical content returns `skipped`, which is what makes re-running capture/materialize idempotent (and what CI's `0 created` check depends on). `exists` means `create_only=True` found the file already there; `refused` means the `truth_state` barrier blocked the write.
- `stable_timestamp: true` keeps the original `timestamp` when title is unchanged, so re-captures don't churn diffs.

Materialized concepts additionally carry `source_fingerprint` — a hash of the worklog fields that reach the rendered output (`FINGERPRINT_FIELDS` in `pkc_materialize.py`). On the next run a matching fingerprint short-circuits *before* the frontmatter and body are built, so unchanged items never reach `write_concept()`. Adding a field to the rendered concept means adding it to `FINGERPRINT_FIELDS`, or that field will never trigger a re-render.

`pkc_materialize.py` reports these as **`unchanged`**, distinct from `write_concept()`'s **`skipped`**. The split is load-bearing: `skipped` means rendered, compared, and discarded — which was already happening before fingerprints existed. Only `unchanged` proves nothing was rendered, and CI asserts on exactly that.

Bypassing this function (writing Markdown directly) breaks idempotency and the truth-state contract.

### Concept types → directories

`CATALOGS`, `TYPE_TO_DIR`, and `DEFAULT_RELATIONS` in `pkc_common.py` are the source of truth. Adding a concept type means touching, in this order: `TYPE_TO_DIR` (+ `CATALOGS` if it gets its own directory) → a skeleton in `templates/` → the catalog `case` list in `scripts/pkc-curate.sh` → a sample under `sample-knowledge/`.

### Graph edges

Edges are typed and live in two places at once: `links: [{target, rel}]` in frontmatter *and* a Markdown link in the body's `## Related` section. `add_typed_link()` maintains both and dedupes. Targets are always **absolute in-bundle paths** (`/decisions/foo.md`). See `docs/typed-edges.md` for which `rel` to use; never invent an edge the source material doesn't state.

### Adding a capability = 4 files in lockstep

1. `skills/<name>/SKILL.md` — the agent procedure (frontmatter `name` + `description`; the description is what triggers it)
2. `commands/<name>.md` — thin wrapper that says "run the `<name>` skill", passing `$ARGUMENTS`
3. `scripts/pkc_<name>.py` — the deterministic part
4. CI step (`.github/workflows/ci.yml` **and** `tools/ci-local.sh`) + README/AGENTS.md tables

Skills reference scripts as `"${CLAUDE_PLUGIN_ROOT}/scripts/…"` — never a relative path, since the plugin runs from an install directory, not the repo.

### `hooks/` holds two unrelated hook systems

Do not "tidy" this directory — it is deliberately dual-purpose:

- `hooks/hooks.json` — the **Claude plugin** manifest, registering two hooks at opposite ends of a turn:
  - `UserPromptSubmit` → `scripts/pkc_auto_context.py`. Detects a `features/` path (that exists, and is `type: Feature`) or a ULID matching a Feature's `worklog_id`, and emits that Feature's tiny pack as `hookSpecificOutput.additionalContext`. Gated by `pkc.pack.auto_inject_on_feature`. **Silence is the contract** — its stdout lands in context on every single turn, so detection stays narrow and every failure path exits 0 printing nothing. Both halves are asserted in CI; a loose matcher here is a permanent context tax.
  - `PostToolUse` on `Write|Edit|MultiEdit` → `scripts/pkc-curate.sh`. Walks up from the edited file looking for an `index.md` containing `okf_version` (or `.okf/`, `knowledge/`), refreshes that catalog's `index.md`, and runs a non-fatal validate. Silent no-op outside a bundle — keep it that way; a hook that errors blocks edits.
- `hooks/pre-commit`, `hooks/pre-merge-commit`, `hooks/commit-msg` — **git** hooks installed by worklog, active via `git config core.hooksPath hooks`.

They don't shadow each other: `hooks.json` is not a valid git hook name, so git ignores it.

### Split of labor

Deterministic Python owns paths, frontmatter, idempotency, catalogs, and the log. The agent/skill owns judgment: extracting decisions from prose, choosing edge types, writing bodies. When in doubt, push work into a script.

## Rules

1. Valid OKF Markdown only — frontmatter with at least `type` and `title`, absolute links, typed `rel`.
2. Use `scripts/pkc_*.py` for anything deterministic; don't hand-roll file writes.
3. Never invent edges. Never hand-edit `.work/*.jsonl` — WikiTicket owns work status, use repo-local `bin/worklog`.
4. Default context pack: 2 hops / ~20 nodes; tiny pack: 1 hop / ≤8 nodes.
5. Retrieval isolation: spawn `knowledge-retriever` (`/pkc-retrieve`) for Q&A context. Do not run `pkc_search` / `pkc_pack` inline in the parent turn.
6. After any capture: refresh catalogs + append one line to `log.md`.
7. Releases bump the version in **eight** places: `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `.grok-plugin/marketplace.json`, `.codex-plugin/plugin.json`, `.cursor-plugin/plugin.json`, root `plugin.json`, `marketplace.json`, `package.json`, and the README table — plus a `CHANGELOG.md` entry. `TestManifestVersions` fails on any drift between the manifests.
8. After script changes: `python3 tests/test_pkc.py` **and** `npm run validate`.
9. Secrets/PII: capture paths run through `scrub_text()`; keep new ingestion paths (transcripts, PRs, threads) scrubbed by default.

## Reference

- `sample-knowledge/` is the golden fixture and CI's test subject — the full Discovery → Experiment → Meeting → Decision → Feature → Design → CodeChange → Release chain. Keep it valid.
- Config: `.pkc/config.example.yml`, schema in `.pkc/config.schema.json`.
- Docs: `docs/design.md` (module boundaries, data flows) · `docs/typed-edges.md` · `docs/prd.md`.
- `docs/vision.md` is hand-written (themes, brainstorm, non-goals). `docs/roadmap.md` is **generated** from `.work/` — see the policy block below.
- `AGENTS.md` mirrors this file for Grok Build / Codex-style hosts — update both together. It is a real file, not a symlink, because the two hosts get deliberately different content.

<!-- worklog:policy:start -->
## Work tracking policy

- Every plan MUST end by running `worklog plan-capture` — it writes
  `docs/plans/<date>-<slug>.md` and appends the plan's steps as work items.
- Work discovered mid-flight that wasn't in the plan: run
  `worklog add --unplanned --discovered-during <item>` BEFORE doing the work.
- Never hand-edit `.work/*.jsonl` (use `worklog`) or `docs/roadmap.md`
  (it is generated; change the work items instead).
- After changing work items, run `worklog roadmap-render` and commit the log
  and roadmap together.
<!-- worklog:policy:end -->

<!-- worklog:taxonomy:start -->
## Work taxonomy

Every work item sits on four independent axes:

| Axis | Field | Values | Answers |
|---|---|---|---|
| Level | `level` | epic / story / task / subtask | size & place in the parent tree |
| Kind | `kind` | feature / bug / ops / triage | nature of the work |
| Milestone | `milestone` | free string (e.g. v0.6.0) or null | what ships together |
| Planned | `unplanned` + `discovered_during` | bool + ULID | deliberate vs discovered |

Rules (the validator enforces these; apply them when proposing items):
1. Kind is free at story/task/subtask.
2. Epics are `feature` or `ops` only — a bug is never epic-sized.
3. `kind` defaults to `triage` when omitted — never silently default to feature.
4. `bug.parent` is optional; bugs may float free of any epic.
5. `milestone` lives on leaves (story and below); an epic's milestone derives from its children.
6. `triage` and `ops` both trend down: triage shrinks by classifying, ops by automating.

When trackable work surfaces in conversation, propose an item inline as part of
the normal response — "want me to file this? `level:story kind:feature
parent:<ulid> milestone:v0.6.0`" — and create it only on assent, via the
work-track or plan-capture skill. When unsure of the kind, propose `kind:triage`
with the open question stated — triage is the honest default, never a confident
guess. This inline path is the default; the flag-gated classifier (`classifier:`
in `.work/config.yml`, off by default) is the escape hatch for teams where work
keeps escaping the log.
<!-- worklog:taxonomy:end -->
