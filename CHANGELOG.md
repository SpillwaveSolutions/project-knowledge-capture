# Changelog

## Unreleased

## 0.13.0 — 2026-12-16

Search release (planning-board #406). What changes for you:

- Search ranks with BM25 by default and matches whole words only, so "if"
  no longer hits "verified" and "log" no longer hits "catalog".
- Plural and verb forms now match each other ("cookie" finds "cookies",
  "decide" finds "decided") through Porter2 stemming.
- Trust and lifecycle frontmatter no longer changes search order; only
  content is scored.
- Ticket references like IF-123 stay whole, and a missing or mistyped
  bundle is an error instead of a silent fallback to sample data.
- An explicit `--bundle` folder is searched as given, even without a root
  `index.md`.

### Methodology

- Every merged search change was scored as its own lever in the retrieval
  lab before merge (PKC track, plugin's own `pkc_search.py`, gold set of 36
  frozen rows). Stage 1 is a $0 deterministic recall and rank check, main vs
  PR, each arm run twice with `PYTHONHASHSEED=0`. Verdicts are ordered
  INVALID > HARM > PASS > NEUTRAL > HOLD. No LLM judge was run, so model
  spend was $0.
- BM25 default plus whole words (PKC#99) and Porter2 plus the whole-word
  keyword field (PKC#100) were scored as levers L2, L2c, L2t, L7 and L2d.
  Final verdicts: L2, L7 and L2d NEUTRAL; L2c PASS; L2t crash check OK.
- An earlier PKC#99 version scored INVALID because it refused bundles
  without a root `index.md`. `78b5981` fixed that (explicit `--bundle` is
  searched as given) before rescoring.
- A bm25 coordination factor (`984ca60`) scored HARM (0 better, 7 worse) and
  was reverted (`6db0b51`) before merge.
- The scoring plan and every result set went through Tech Council review
  (Grok, Codex and Claude Opus seats) over many rounds. The final round (9d)
  passed at 75/100 with 0 blockers.
- Porter2 `okf_stem.py` matches snowballstemmer 2.2.0 on the Snowball
  English vocabulary (details below).

### Details: stemming and keyword field (PKC#100)

- **Real stemming.** The old suffix chopper stripped "es" before "s" and
  never restored a final "e", so "table"/"tables", "cookie"/"cookies",
  "process"/"processes", "decide"/"decided" and "source"/"sources" were
  different tokens (13 of 15 common pairs split). BM25 now uses Porter2
  (Snowball English) from the new stdlib-only `scripts/okf_stem.py`, on both
  the index and the query side.
- **Keyword field on whole words.** The meeting-kind extractor matched
  substrings, so "recall" and "callback" added "call", "async" added "sync",
  "preview" added "review" and "demonstrate" added "demo". It now matches
  whole words (plural allowed).

Tests and scoring:

- `okf_stem.py` matches snowballstemmer 2.2.0 on all 42,646 words of
  snowball-data's english/voc.txt. The same file (sha256 8ec784f0) ships in
  SAC, PKC, RKC and DEKC.
- Three new tests fail on the base branch and pass here. "if", "ie" and
  "tif" still match nothing in notes that say "notify" and "diff", on both
  rankers.
- The sample-bundle CI smoke for "why JWT refresh cookies" now ranks the
  "JWT vs session-cookie spike" experiment first (it says "cookie", which now
  matches "cookies") and the JWT decision third. The smoke now checks the
  decision is in the top 3.
- Lab-scored under planning-board #406 (one lever, PKC read) and merged
  2026-12-13 in PKC#100.

### Details: BM25 default and whole words (PKC#99)

- **BM25 is the default.** `pkc_search.py` ranked with AND-matched substring
  counts unless you passed `--rank bm25`, so CLI and skill users got the old
  search. BM25 with the keyword field is now the default; `--rank terms`
  keeps the legacy match.
- **Whole words only.** Both rankers match whole word tokens. "if" no longer
  matches "verified", and "log" no longer matches "catalog".
- **Stop words.** The common English stop words are dropped in both rankers.
- **Trust and lifecycle frontmatter are not content.** `status`,
  `truth_state`, `verified`, `generated` and `confidence` are no longer
  scored. On the OKF v0.3 migration this frontmatter reordered 29 of 36
  searches with no content change.
- **Ticket references stay whole** (`b4b2cf8`). In BM25 the stop word "if"
  was dropped inside IF-123, so only "123" matched and PR-123 outranked the
  real page. A reference (letters, hyphen, digits) is now one token matched
  whole; stop words apply only to standalone words. `--rank terms` already
  kept IF-123 whole.
- **A missing or wrong bundle is an error** (`99082a1`). Search used to fall
  back to `sample-knowledge/` or `.okf/` when the configured root was
  missing, so a typo returned answers from sample data. It now exits 1 with
  "bundle not found"; the implicit root must contain `index.md`.
- **An explicit `--bundle` is searched as given** (`78b5981`). A folder
  passed with `--bundle` is searched even without a root `index.md` (lab
  brains keep `index.md` only inside type folders).

Tests and scoring:

- New tests fail on 0.12.0 and pass here: BM25 is the default, the old and
  new trust/lifecycle shapes give identical BM25 results and scores, and
  substrings and stop words match nothing.
- Earlier PKC tuning ran on the pre-fix ranker. It was re-measured under
  planning-board #406 before this release (see Methodology above).

## 0.12.0 — 2026-12-08

OKF v0.3 release. What changes for you:

- **Trust tiers.** `write_concept` writes `generated: {by, at}` and
  `verified` events, and doctor, digest, and release notes report the tier.
- **Migrated bundles read.** A bundle that the one-pass `okf_migrate.py`
  migrated still reads in every PKC report.

### Methodology

- **One-pass migration, tested on heavy legacy fixtures.** Second Brain
  Core's `okf_migrate.py` does every OKF v0.3 repair in one pass. Its suite
  (more than 270 tests) runs it on fixtures that carry the legacy spellings found in real
  brains.
- **Retrieval checked before and after.** Each apply runs the real recall and
  the trust tier for every concept before and after the rewrite. If the
  rewrite breaks recall, the run rolls back and keeps the old bytes.
- **13 Tech Council review rounds.** Three reviewer seats (Grok, Codex, and
  Claude Opus) graded the migration in each round. The final round passed at
  79/100 with no reproduced blockers.
- **A live repair of one private brain.** The migration ran on a
  2,535-file private brain: it rewrote 2,293 files and held 242 for a later
  fix. Retrieval did not change, and a second run found 0 changes.
- **Derived ranking measured before release.** The retrieval lab ran
  `OKF_RANK=derived` on the #315 KPIs. Recall and tokens were identical to
  the default ranking, so derived ranking ships off.

### Details

- **OKF v0.3 trust shapes (planning-board #365).** `write_concept` converts
  the booleans capture scripts pass into `generated: {by, at}` and
  `verified: [{by, at}]` (sections 5.2 and 5.3). `generated.at` is the
  concept's `timestamp`, so `stable_timestamp` keeps a review current. A
  script's `verified: true` is a machine event by `pkc/capture`; PKC never
  writes a `human:` event. Earlier events are never dropped by a recapture.
  New `trust_tier`, `is_verified` and `concept_time` helpers; doctor,
  digest and release notes use them, so a bundle migrated by the one-pass
  OKF v0.3 migration (no `timestamp`, time in `generated.at`) still reads.
  Doctor and digest JSON add `trust`. sample-knowledge trust fields are
  migrated. Not yet in this release: index/log shapes (#364) and status
  words (#366) for PKC bundles, which need PKC reader support first.


### Independent review verdict

Overall verdict: the December effort went well on engineering honesty, with real mechanical retrieval wins but uneven coverage. SAC 0.6.0 is the clearest win — side-by-side module recall jumped from about 6% to 100%. RKC's block-subject fix reproduced; big judged scores stay lab-only. PKC nested edges and BM25 check out; the private-brain follow-up bump is unverified. DEKC is a migration cut, grade flat at 0.915. Headline LLM-judged percentages are credible but not re-runnable from public artifacts.

Independent side-by-side review dated 2026-12-11 (deterministic proxies + in-repo
harnesses; LLM-judge scores not re-run). Full write-up also kept at
[docs/capture-plugin-release-review.md](docs/capture-plugin-release-review.md).

### Independent review analysis

#### Capture plugin release review

Review of recent SpillwaveSolutions OKF ContentPack releases for **system-architecture-capture (SAC)**, **project-knowledge-capture (PKC)**, **research-knowledge-capture (RKC)**, and **data-engineering-knowledge-capture (DEKC)**, plus **okf-plugin** where shared methodology / eval harness ties in.

Primary evidence: tagged releases, `CHANGELOG.md`, GitHub release bodies, in-repo eval docs/tests, and **side-by-side empirical runs** on a cloud VM (2026-12-11). No Anthropic API key was available, so LLM-judge answer-accuracy numbers from the "second-brain retrieval lab" could **not** be re-scored; deterministic proxies and in-repo harnesses were run instead.

##### Shared release wave (OKF v0.3)

| Plugin | Latest tag | Tag SHA (short) | Published (America/Chicago) | Theme |
|--------|------------|-----------------|-----------------------------|--------|
| okf-plugin | v0.9.0 | `8aeb498` | 2026-12-08 11:11 CT | Trust tiers, body edge mirrors, derived rank opt-in |
| PKC | v0.12.0 | `e470fbf` | 2026-12-08 11:11 CT | Trust shapes in writers / doctor / digest |
| SAC | v0.7.0 | `eafa147` | 2026-12-08 11:11 CT | Trust shapes + YAML-safe quoting |
| RKC | v0.4.0 | `0f74426` | 2026-12-08 11:12 CT | Trust + lifecycle + edge mirror |
| DEKC | v0.6.0 | `b2635e9` | 2026-12-11 08:25 CT | OKF v0.3 on second-brain-core v0.4.0 (`0c45aec`) |

Shared methodology claimed for the OKF v0.3 cut (copied across SAC/PKC/RKC/okf-plugin changelogs; DEKC has a parallel but distinct check story):

- One-pass `okf_migrate.py` with **>270** Core tests on legacy fixtures
- Retrieval checked before/after each apply; rollback if recall breaks
- **13** Tech Council rounds (Grok, Codex, Claude Opus); final **79/100**, no reproduced blockers
- Live repair of a **2,535**-file private brain: **2,293** rewritten, **242** held; second run **0** changes; "retrieval did not change"
- `OKF_RANK=derived` measured on "#315 KPIs": recall and tokens **identical** to default → ships **off**

**Assessment of that shared claim:** process discipline looks real (fail-closed migration, CI validator baselines, Tech Council). The private-brain and #315 KPI numbers are **not independently reproducible** from public checkouts. Identical copy-paste of the methodology block across plugins is a documentation risk (looks like one experiment, not four).

---

##### 1. system-architecture-capture (SAC)

###### What changed recently

| Version | Date | SHA | Highlights |
|---------|------|-----|------------|
| **v0.7.0** | 2026-12-08 | `eafa147` | OKF v0.3 trust shapes, YAML-safe quoting, OKF validator in CI |
| **v0.6.0** | 2026-12-05 | `bd40c6a` | **Code retrieval core** from retrieval lab (#344): module code bodies, BM25+identifier search, section reads, reader loop; nested `rel:` maps |
| v0.5.7 | 2026-09-19 | `8f24df0` | rg-path / fail-closed rg (baseline for retrieval claims) |

Doc: `docs/retrieval-lab.md` in the SAC repo.

###### Claimed evals & numbers

**Harness (lab):** frozen facts on book-gen + **skilz-cli @ `a6df487`** (26 tuning / 12 held out); Haiku answers; blind Sonnet judge (1 / 0.5 / 0); held-out never used for tuning; winners confirmed with 3 repeats; judge–human agreement claimed **97%**.

**Claimed before/after on plugin output (skilz-cli):**

| | Tuning | Held out | Recall@5 | Tokens |
|---|--------|----------|----------|--------|
| 0.5.7 (1 run) | **0.308** | **0.250** | **0.00** / **0.00** | ~5k |
| 0.6.0 (3 runs) | **0.840** | **0.944** | **0.73** / **0.67** | ~7k |

Not shipped: lazy reader (held-out **0.958 → 0.833**), book-gen extras, doc2query, extra hop.

###### Empirical verification (this review)

**Compared:** SAC **v0.5.7** (`8f24df0`) vs **v0.6.0** (`bd40c6a`).

**Corpus:** public `SpillwaveSolutions/skilz-cli` at `a6df487420298642d44ca15d50e301fea3387bed` (matches changelog).

**Procedure:** `sac_scan.py --domains code` + `sac_capture.py --scan-json` into separate knowledge trees; then deterministic **module-page recall@5** over 65 queries (25 non-test `src/` module-name queries + 40 symbol queries, seed `20261205`). Gold = owning `modules/<slug>.md`. **3 repeats** each version.

| Version | module recall@5 (3 runs) | mean | pstdev | stub/WriteEvent as top-1 |
|---------|--------------------------|------|--------|---------------------------|
| 0.5.7 | 0.062, 0.062, 0.062 | **0.062** | **0.000** | **0.938** |
| 0.6.0 | 1.000, 1.000, 1.000 | **1.000** | **0.000** | **0.000** |

Also: `tests/test_source_recall.py` on v0.7.0 — **OK** ×3 (test absent on 0.5.7).

**Could not re-run:** judged answer accuracy **0.25 → 0.944** (no frozen 38-question set in-repo; no Anthropic API for Haiku/Sonnet judge).

**Assessment:** Directional claim is **strongly supported**. 0.5.7 retrieval is dominated by Function/Method stubs and WriteEvents (matches lab narrative that recall@5 was ~0). 0.6.0 credits module pages and is deterministic. Our proxy is *easier* than the lab's held-out set (we get 1.00 module recall vs their 0.67 source-file recall@5), so it does **not** independently certify **0.944** judged accuracy — but the magnitude of the retrieval fix is real, not noise (pstdev 0).

**Concerns:** Baseline judged score used **1 run** vs 3 for 0.6.0; lab questions not public; Python-only code bodies.

---

##### 2. project-knowledge-capture (PKC)

###### What changed recently

| Version | Date | SHA | Highlights |
|---------|------|-----|------------|
| **v0.12.0** | 2026-12-08 | `e470fbf` | OKF v0.3 trust shapes |
| **v0.11.0** | 2026-12-06 | `a8b9323` | Opt-in BM25 + schema keyword field; follow-up reads |
| **v0.10.2** | 2026-12-05 | `734fc8c` | Nested `rel:` map edges restored (lab-found) |
| v0.10.1 | 2026-10-21 | `80712a7` | Schema completeness (pre–nested-rel / BM25) |

###### Claimed evals & numbers

Private client brain (**3,607** notes; not in repo). **36** frozen Qs (22 tune / 14 holdout). Haiku + blind Sonnet.

**v0.11.0 BM25 + keyword field (3 runs):**

| | Tuning | Held out | Tokens |
|---|--------|----------|--------|
| Before | 0.852 | 0.917 | 8.8k |
| After | **0.917** | **0.905** | **7.3k (−17%)** |

Plugin-only recall@5: tuning **0.64 → 0.73**; held out **0.86 → 0.86**.

Follow-up reads (1 run each): held out **0.893 → 0.964**; all-36 **0.917 → 0.944**.

**v0.10.2 nested `rel:`:** **597** dropped edges on that brain; judged scores **unchanged** with fix alone; graph hop rejected (1.9× tokens, recall@5 **0.69 → 0.53**).

###### Empirical verification

**Nested `rel:` edge coverage** (synthetic map with 4 expected targets; 3 runs):

| Version | SHA | Coverage of 4 edges | pstdev |
|---------|-----|---------------------|--------|
| 0.10.1 | `80712a7` | **0.25** (links: only) | 0 |
| 0.10.2 | `734fc8c` | **1.00** | 0 |
| 0.12.0 | `e470fbf` | **1.00** | 0 |

**BM25 keyword proxy** (4-note synthetic brain where answers hang on people/date/id fields; `use_rg=False`, `use_index=False`; 5 queries; 3 runs):

| Setup | recall@5 mean | pstdev |
|-------|---------------|--------|
| 0.10.2 default (terms) | **0.00** | 0 |
| 0.11.0 / 0.12.0 `--rank terms` | **0.00** | 0 |
| 0.11.0 / 0.12.0 `--rank bm25` | **1.00** | 0 |

**Source recall unit test:** absent on 0.10.1; **OK** ×3 on 0.10.2, 0.11.0, 0.12.0.

**Could not re-run:** private 3,607-note judged scores; follow-up end-to-end Haiku/Sonnet loop.

**Assessment:** Nested-rel fix is **confirmed** and was a real graph hole. BM25+keyword field shows a **large, deterministic** gain on a keyword-shaped fixture aligned with the changelog's ablation story (weight 0.25). Held-out judged gain for BM25 alone was within noise (**0.917 → 0.905**); the meaningful judged bump they emphasize is **follow-ups** (**0.893 → 0.964** held out) — that part remains **unverified** here. Private corpus → external audit limited.

---

##### 3. research-knowledge-capture (RKC)

###### What changed recently

| Version | Date | SHA | Highlights |
|---------|------|-----|------------|
| **v0.4.0** | 2026-12-08 | `0f74426` | OKF v0.3 |
| **v0.3.2** | 2026-12-06 | `0aa35a3` | Follow-up reads (`--exclude`) |
| **v0.3.1** | 2026-12-05 | `6ce59ec` | Block subject + facet tiebreak; strict verdict rule |
| **v0.3.0** | 2026-12-05 | `1a89c3a` | `rkc_sections.py` dump-section retrieval |
| v0.2.11 | 2026-11-05 | `163164b` | Pre-sections baseline |

###### Claimed evals & numbers

Real multi-vendor research corpus (six deep-research reports + ledger). Frozen/sealed questions; Haiku + blind Sonnet; key-term proxy used in loop.

**Lab / plugin claims (judged):**

| Cut | Metric | Before → After |
|-----|--------|----------------|
| 0.3.0 lab | Sealed holdout (22) | **0.705 → 0.932** |
| 0.3.0 lab | Holdout disagreements (10) | **0.55 → 0.95** |
| 0.3.1 | Former holdout disagreements (now tuning) | **0.75 → 1.00** (with verdict rule) |
| 0.3.1 | Sealed all 21 | **0.833 → 0.952** (with verdict rule) |
| 0.3.2 | Sealed all 21 | **0.952 → 0.929** (authors: gain **not proven**; shipped for parity) |

###### Empirical verification

**`tests/test_sections.py`:** v0.3.0 **10/10 OK** ×3; v0.3.1 **11/11 OK** ×3; v0.3.2 / v0.4.0 **12/12 OK** ×3. v0.2.11: **`rkc_sections.py` absent**.

**Exact block-subject regression** (same question + `per_report=1`, `cap=120` as `test_section_keeps_its_block_subject_and_facet_breaks_ties`; 3 runs):

| Version | `ab12cd3` in NOTES top section | pstdev |
|---------|--------------------------------|--------|
| 0.3.0 | **False, False, False** | 0 |
| 0.3.1 (defaults) | **True, True, True** | 0 |
| 0.3.1 `anchor_ctx=False, facet=False` | **False** ×3 | 0 |
| 0.4.0 | **True** ×3 | 0 |

**Could not re-run:** sealed 21/22 judged scores on the private six-report corpus; 0.3.2 follow-up Haiku loop.

**Assessment:** The **0.3.0→0.3.1** ranking fix that the changelog highlights is **reproduced exactly** and is deterministic. Broader judged jumps (0.705→0.932, etc.) remain **lab-reported only**. Authors correctly **did not claim** a 0.3.2 score win (sealed **0.952→0.929**); that honesty is a positive validity signal. Small sealed N (21) ⇒ one question ≈ ~0.05 score — noise floor matters (they document answer-to-answer variance on identical context).

---

##### 4. data-engineering-knowledge-capture (DEKC)

###### What changed recently

| Version | Date | SHA | Highlights |
|---------|------|-----|------------|
| **v0.6.0** | 2026-12-11 (tag; changelog header 2026-12-08) | `b2635e9` | OKF v0.3 + fail-closed migrate (#60/#62); sample validator **33 err / 246 warn → 0 / 0** |
| v0.5.3 | 2026-09-12 | `81002fd` | Plan → signal-gated orch/ELT fan-out |
| v0.5.2 | 2026-09-12 | `46c9f64` | Query-time `data-retriever` |
| v0.5.0 | 2026-08-30 | `4926577` | Retrieval ladder (SQLite/FTS5 + rg) |

###### Evals that exist

**Not** the retrieval-lab judged Q&A loop. Instead:

- Rubrics under `evaluation/` in the DEKC repo (RE aggregate threshold **0.75**; lineage **0.80**; business **0.72**; stream/job **0.70**)
- Automated partial scores: `scripts/dekc_grade.py`
- Adversarial LLM skeptics (process, not published numerical before/after in recent changelogs)
- Release notes for 0.6.0: retrieval **identity** check on sample (search/lineage/pack same ranking); Tech Council rounds; fail-closed migrate fixes

**No claimed judged-answer before/after** for DEKC in the Dec retrieval-lab wave.

###### Empirical verification

**`dekc_grade.py --bundle sample-knowledge --json`**, 3 runs each:

| Version | SHA | score | pass | pstdev | criteria (stable) |
|---------|-----|-------|------|--------|-------------------|
| 0.5.3 | `81002fd` | **0.915** | True | 0 | structural 0.9, lineage 1.0, stream/job 1.0, business 0.92, evidence 0.645, adversarial 1.0 |
| 0.6.0 | `b2635e9` | **0.915** | True | 0 | **identical** |

**`tests/test_retrieval_ladder.py`:** OK ×3 on both 0.5.3 and 0.6.0.

**Assessment:** Recent DEKC release is a **schema/migration correctness** cut, not a retrieval quality leap. Automated grade **unchanged** — consistent with "retrieval did not change" messaging. Rubric/adversarial RE grading is a **different** eval family (capture fidelity), sound as a gate, but **no public before/after RE scores** were claimed or found for this window. Evidence criterion stuck at **0.645** on the sample (below some human-rubric bars) — grade still passes via other weights.

---

##### 5. okf-plugin (shared substrate)

| Version | Date | SHA | Role in this story |
|---------|------|-----|--------------------|
| **v0.9.0** | 2026-12-08 | `8aeb498` | OKF v0.3 envelope; derived rank opt-in (off) |
| v0.8.5 | 2026-12-05 | `7ad38f0` | Nested map keys no longer clobber `type` |
| v0.8.4 | 2026-12-05 | `14aeee0` | Nested `rel:` parse (same lab finding as PKC 0.10.2; recall@5 hop experiment **0.69 → 0.53**) |

Shared harness: **second-brain retrieval lab** (planning-board #344 / #315), not a package inside these four repos. Frozen questions and private brains are **outside** public plugin trees. okf-plugin contributes parser/validate/pack ranking; domain retrieval gains land in SAC/PKC/RKC.

---

##### Empirical method notes (controls)

| Control | What we did |
|---------|-------------|
| Same machine | Cloud VM, 2026-12-11 |
| Version pinning | `git worktree` detached at release tags (SHAs above) |
| Same corpus | skilz-cli @ `a6df487` for SAC; shared fiction fixtures for RKC/PKC synthetics; each DEKC tag's own `sample-knowledge` |
| Repeats | 3 runs wherever scores reported; pstdev recorded |
| Stochastic LLM judge | **Not available** (`ANTHROPIC` unset) — stated as blocker, not estimated |
| Lab frozen Q sets | **Not in public repos** (org code search for sealed/holdout artefacts returned 0) |

---

##### Overall verdict

**The December effort went well on engineering honesty and on the retrieval cuts that shipped with measurable harnesses — with uneven coverage across the four plugins.**

1. **SAC 0.6.0** is the clearest win: lab claims are ambitious (**0.25 → 0.944** held-out judged), and our independent skilz-cli capture/search proxy shows a **deterministic collapse of stub pollution** (module recall@5 **0.062 → 1.000**, pstdev 0). Judged accuracy itself is still **lab-only**.
2. **RKC 0.3.x** methodology is the most carefully documented (sealed sets, disclosed retuning, 0.3.2 **non-claim**). We **reproduced** the headline 0.3.1 block-subject fix exactly; large judged deltas remain unreplicated without the private corpus + API.
3. **PKC 0.10.2 / 0.11.0** fixes are real (nested edges **0.25 → 1.0** coverage; BM25 keyword proxy **0 → 1** on a schema-keyword fixture). The private-brain judged follow-up bump is plausible but **unverified** here; BM25 alone was already near ceiling on holdout in their own table.
4. **DEKC 0.6.0** succeeded as an **OKF v0.3 / migrate fail-closed** release (validator 33/246 → 0/0). It is **not** part of the retrieval-lab accuracy race; our grade scores are **flat at 0.915**.
5. **Shared validity risks:** private corpora and unpublished question files; LLM-as-judge without public transcripts; tiny sealed N for RKC; copy-pasted OKF v0.3 methodology block; SAC baseline judged run count = 1. None of that invents the gains we *could* measure — those gains are large and zero-variance on deterministic proxies.

**Bottom line:** Recent capture-plugin releases couple a coordinated OKF v0.3 migration with a serious retrieval-lab pass on SAC/PKC/RKC. Independent side-by-side runs **confirm** the mechanical retrieval improvements (SAC module recall, RKC block-subject ranking, PKC nested edges + BM25 keywords) and show **no DEKC grade regression**. The headline LLM-judged percentages are **credibly reported** but **not re-executable** from public artifacts without the private brains and model API.

## 0.11.0 — 2026-12-05

Opt-in BM25 search with a keyword field built from the PKC schemas, and
follow-up reads in `knowledge-retriever`. Default `pkc_search` ranking is
unchanged. Measured by the second-brain retrieval lab (planning-board #344).

### Added

- **`pkc_search.py --rank bm25`** (opt-in; the default `--rank terms` is
  unchanged). OR-semantics BM25 over title, description, tags, key frontmatter
  fields (status, date, attendees, owner, severity, ...), linked-note titles and
  body, with light suffix stemming. A question rarely repeats every word of the
  note that answers it, so AND matching drops the right note.
- **Keyword field** (`scripts/pkc_rank.py`). Each note gets a short,
  searched-only field built from what the PKC schemas already know: type and
  aliases, people (attendees, deciders, owner, names in the body), dates (ISO
  and "Oct 21" forms, month names), ids (ticket/ADR/PR numbers, worklog_id,
  external_id, branch, parent), meeting kind (status, standup, handoff, ...),
  status/severity/priority/level/kind, system names (acronyms, CamelCase),
  titles of linked projects/features/epics/meetings/decisions, and typed-link
  rel names. It is scored as its own BM25 field at weight 0.25
  (`--keys-weight`, 0 turns it off).
- **`--exclude`** leaves already-read notes out, for follow-up searches.
- `knowledge-retriever` now searches with `--rank bm25 --limit 8`, opens the 3
  best notes, and may run up to 2 follow-up rounds of at most 3 targeted
  searches (`--exclude` the notes already read) when a name, date, number,
  reason or current state is still missing.

### How we found and checked it (methodology)

- **Corpus and questions.** The second-brain retrieval lab (planning-board
  #344) loaded a real private client PKC brain (3,607 notes; not named, and
  none of its content is in this repo or its tests). 36 questions with gold
  answers were frozen before any run: 22 for tuning, 14 held out and never
  tuned on.
- **Judging.** Claude Haiku answers each question from only the retrieved
  context. A separate Claude Sonnet judge, blind to the setup and with answers
  under shuffled random keys, grades each answer against the gold
  (correct 1, partial 0.5, wrong 0).
- **Loop.** One change per round, stop after 3 rounds without improvement.
  Keyword-field weight on the tuning set: 1.0 scored 0.841, 1.0 without people
  0.773, 0.5 0.864, **0.25 0.909**, 0.1 0.864.
- **Before / after (3 runs each).** Tuning 0.852 to **0.917**; held out 0.917
  to **0.905**, within run-to-run noise. Context per question 8.8k to
  **7.3k tokens (-17%)**.
- **Plugin check.** The shipped ranker, run on the same private copy without a
  model: tuning recall@5 0.64 to **0.73** with the field, held out 0.86 to
  0.86.
- **Cost.** All answering and judging ran through Claude Code subagents on a
  subscription; no paid API runs.
- **Follow-up reads, end to end.** Haiku ran the real retriever procedure
  against the shipped `pkc_search --rank bm25` on the same private copy:
  search, open the 3 best notes, answer; then the same with up to 2
  follow-up rounds. Blind Sonnet judge, one run each:

  | | tuning (22) | held out (14) | all 36 | notes opened (est. tokens) |
  |---|---|---|---|---|
  | single pass | 0.932 | 0.893 | 0.917 | ~4.5k |
  | with follow-up rounds | 0.932 | **0.964** | **0.944** | ~4.3k |

  The follow-up rounds fixed the held-out "when" question below and a
  superseded-login question (the first notes described the old state); they
  cost one partial and one miss on the tuning set, so tuning tied. Token
  figures count only the notes opened, estimated at 4 characters per token.
- **Known gap.** One held-out question (a "when" question) failed in all 3 runs
  with the field. Its source note was in neither context, with or without the
  field, so it was left alone rather than tuned on. With follow-up reads in
  the real retriever it is answered.

### Fixed

- Search results no longer crash the text renderer when an unquoted
  `description` contains `: ` (the mini-parser returns a one-key map there);
  title and description are rejoined as text.

## 0.10.2 — 2026-12-05

Typed links written as a nested `rel:` map are no longer dropped. Found by the
second-brain retrieval lab (planning-board #344).

### Fixed

- **Nested `rel:` maps are read as typed edges.** Some brains write typed links
  as a map instead of the `links:` list:

  ```yaml
  rel:
    decides:
      - /decisions/use-queue.md
    follows_up: /meetings/kickoff.md
  ```

  The parser kept the map, but every edge reader only looked at `links:`, so
  these edges never reached `pkc_pack`, the index, `pkc_doctor`,
  `pkc_validate` (bug-link rules) or release notes. A new
  `frontmatter_links()` in `pkc_common` merges both forms (`links:` first) and
  all of those readers now use it. Targets must still be bundle-absolute.

### How we found and checked it (methodology)

- **Where it showed up.** The retrieval lab loaded a real private client PKC
  brain (3,607 items; not named, and none of its content is in this repo or
  its tests) and found 597 typed edges written in the `rel:` map form that
  every reader skipped.
- **Proof.** A synthetic fixture (a meeting with two `decides` targets, one
  `follows_up` and one `links:` entry) reproduces the drop. The new tests in
  `tests/test_pkc.py` (`TestNestedRelMap`) fail on 0.10.1 and pass on 0.10.2:
  edge extraction returns all four edges and a one-hop pack reaches all four
  targets.
- **Effect on answers.** The lab scores retrieval with 36 frozen questions
  about that brain (22 tuning, 14 held out, frozen before any run). Haiku
  answers from what retrieval returns; a separate Sonnet judge grades each
  answer against a gold answer without seeing the setup (correct 1, partial
  0.5). With the fix and no link-following, no verdict changed: this release
  restores data, it does not change ranking.
- **What we did not ship.** Following those edges one hop at query time
  (`graph_hops 1`) fixed one miss but cost 1.9x the tokens and lowered
  recall@5 from 0.69 to 0.53, so packs keep their existing behaviour and no
  default changed.
- **Cost.** Answers and judging ran through Claude Code subagents on a
  subscription; no paid API runs.

## 0.10.1 — 2026-10-21

Every registry concept now has a JSON Schema. New fields are optional, so documents written by 0.10.0 still validate.

### Added

- Schema files for `Acceptance`, `Assumption`, `Design`, `Discovery`, `Experiment`, `Package`, `Question`, `Requirement`, `Specification`, and `Release`.
- `Release` declares optional `version`, `tag`, and `date`. There is still no Sprint type.
- `Story` declares optional `sprint` and `release`. `sprint` is a label. Prefer a typed link to a `Release` instead of the `release` string.
- `UserStory` declares the fields capture already wrote: `persona`, `capability`, `outcome`, `priority`, `acceptance_criteria`, `requirement_ids`.
- `Persona`, `JourneyStage`, `UserJourney`, and `Scenario` declare the optional fields their templates and the PRD capture already used.
- `tests/test_concept_schemas.py` fails if a registry concept has no schema, or if any field other than `type` and `title` is required.

## 0.10.0 — 2026-10-21

PRD narrative layer. A journey section can be stored and linked through to the backlog.

### Added

- Product-plane types: `Persona`, `UserJourney`, `JourneyStage`, `Scenario`, `UserStory`.
  `UserStory` is not the WikiTicket `Story`.
- Relations: `for_persona`, `covers`, `stage_of`, `realized_by`, `derived_from`,
  `illustrates`, `has_scenario`, `implements_step`, `traces_to`, `golden_thread_for`.
  `maps_to` now also links a UserStory to its work Story.
- `pkc_capture.py prd --file <json>` and the `pkc-capture-prd` skill. Stages
  become Features. In-scope stages become Epics. Steps become UserStories and
  work Stories. `--no-backlog` skips the work plane.
- Templates, JSON Schemas, sample journey on the auth bundle, and a 2-hop pack
  path from a Feature to the journey that produced it.

## 0.9.6 — 2026-09-19

Symlinked-root patch. Closes #85.

### Fixed

- **Search works on a symlinked bundle root** (#85). `rg` prints resolved
  paths, and `search()` built each hit's display path against the bundle the
  caller passed, so a bundle that still held a symlink did not match and
  `relative_to` raised. Search failed outright. The bundle is the root cause,
  not the line that raised: every engine derives its paths from the bundle it
  is handed, so `search()` now resolves it once. That is one syscall per call,
  not one per file, which is the property `_filter_rg_hits` already protects.
  `candidate_files` still takes the bundle as given, because callers expect
  paths under the bundle they passed.

  Not macOS-only. `/var` is a symlink to `/private/var` there, so every
  temporary bundle reproduces it. A symlinked checkout or a container bind
  mount is the same shape on Linux. CI has neither, which is why it shipped.

### Changed

- `tools/ci-local.sh` parses every `.github/workflows/*.yml` before it runs
  anything else, and fails when the glob finds none. #82 was an unparseable
  `ci.yml` that failed at startup with zero jobs, so `test` and `okf-interop`
  did not run for a week while pull requests still looked green. A workflow
  cannot check itself.
- `CHANGELOG.md` no longer carries a second `## Unreleased` heading left over
  from the 0.7.2 era. Its bullets moved into the 0.7.3 section they describe.

## 0.9.5 — 2026-09-19

Retrieval-ladder parity patch from the v0.9.4 review. Closes #78, #79, #80,
#82 via #81.

### Fixed

- **`ci.yml` parses again** (#82). The v0.9.4 `--summary` assertions embedded
  multi-line `python3 -c` blocks at column 1 inside a `run: |` block; the
  workflow failed at startup with zero jobs on every run since 2026-09-12, so
  `test` and `okf-interop` had not executed in CI for a week. Collapsed to
  single-line `python3 -c`; assertions unchanged.
- **Search parity across engines** (#78). The filename stem no longer enters the
  search haystack (`pkc_search.py`; `pkc_index.py` hay column). A titleless
  concept whose filename matched the query was found by `scan` and the index
  but invisible to the `rg` prefilter, breaking the "identical ranking across
  rungs" contract. Filenames are not content. Index `SCHEMA_VERSION` → 2 so
  existing indexes rebuild themselves. Display titles still fall back to the stem.
- **`find_rg()` fails closed on an unusable override** (#79). `PKC_RG_PATH` /
  `OKF_RG_PATH` / `SECOND_BRAIN_RG_PATH` pointing at a missing or
  non-executable path now disables rg instead of silently falling through to
  `PATH` — the semantics research-graph already uses, so one env var means one
  thing across plugins.
- **`_inbound_via_rg` resolves the bundle once**, not per hit, and applies the
  concept rules on strings (`is_concept_rel`); `rg_list_files` already returns
  resolved paths.

### Changed

- **Auto-context hook injects the summary card** (#80). `pkc_auto_context.py` emits
  `pkc_pack --summary` (with a 2–3 sentence seed excerpt) instead of the
  ranked-nodes pack markdown, so the parent never receives pack bodies —
  consistent with the retrieval-isolation rule (`/pkc-retrieve`).
- `agents/knowledge-retriever.md` step 6 no longer describes `--summary` as pending.

## 0.9.4 — 2026-09-12

Retrieval isolation: a Claude-style sub-agent walks and scores the graph so
hit lists and full pack markdown stay out of the parent working context.
`pkc_search.py` / `pkc_pack.py` remain the deterministic engine.

### Added

- **knowledge-retriever** agent (`agents/knowledge-retriever.md`). Retrieval-only
  child: search, score fit, pack (`--tiny` then optional 2-hop deepen), return a
  Summary Card. Does not capture, write nodes, or open brain sessions.
- **`/pkc-retrieve`** skill. Parent-facing: spawn `knowledge-retriever`; consume
  only the card. Re-spawn to deepen or try an alternate seed. Orthogonal
  architecture questions still fan out to SAC `architecture-retriever`.
- **`pkc_pack.py --summary`**. Compact card-friendly markdown (seed, hops,
  nodes, tokens/budget, reverse-index engine, 5–8 lead nodes, edge count).
  Mutually exclusive with `--mermaid` for stdout shape. `--json` keeps the
  structured result and adds `summary_markdown`, `lead_nodes`, `edge_count`.
  `--summary-seed-excerpt` optionally adds a 2–3 sentence seed excerpt
  (default off). Fail-closed token budget still applies.

## 0.9.3 — 2026-08-31

Correctness patch for catalog rendering and the rg-backed reverse index. Both
defects were found by porting the system-architecture-capture v0.5.4 fixes to
the shared PKC code.

### Fixed

- Catalog rendering no longer crashes on a YAML scalar title. `title: 421`
  parses as an int, and `_escape_link_label()` assumed a string, so one legacy
  title aborted the refresh after capture had already written concepts. Both
  `refresh_catalog_index()` and `ensure_catalog_index()` now share one label
  helper, which also stops a falsy-but-real title (`0`, `false`) from falling
  back to the file stem.
  ([#72](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/72))
- The rg-backed inbound pack no longer drops matches when the bundle is
  addressed through a symlink. `rg_list_files()` resolves its hits, so
  `path.relative_to(bundle)` raised and the handler silently discarded a real
  inbound edge while the pack still reported `reverse_index: rg`.
  ([#73](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/73))

## 0.9.2 — 2026-08-31

Dry-run safety patch for WikiTicket materialization.

### Fixed

- `pkc_materialize.py --dry-run` now makes no changes to the target bundle:
  concepts, catalog indexes, `log.md`, write events, and directories remain
  byte-for-byte unchanged. JSON and text reports distinguish planned creates
  and updates from applied actions.
  ([#69](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/69))

## 0.9.1 — 2026-08-30

Patch for the v0.9.0 retrieval ladder. Git + Markdown stays source of truth.

### Fixed

- Cold index build no longer `DELETE FROM fts` per new file. FTS5 cannot look
  up by a plain column, so that delete scanned the growing table once per file
  (O(N²); ~43 s at 10k concepts). New rows skip both the FTS and edges deletes;
  incremental updates still delete so REPLACE cannot leave a duplicate FTS row.
  ([#66](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/66))
- Index-backed search no longer materializes `iter_concepts` or
  `Path.resolve()`s the universe against every hit. Prefix filter is a string
  `startswith`. rg hits convert to bundle-relative strings and apply the
  concept skip rules on path parts. Broad terms match scan cost; selective
  terms drop toward refresh cost.
- `test_setup_install_without_yes_exits_2` no longer assumes the machine has
  no `rg` on PATH. Empties `PATH` and restores `PKC_RG_PATH` via `addCleanup`.
- `_upsert_node` stores the pre-scan mtime+size instead of re-statting after
  the read (TOCTOU: a write between read and stat stored a fresh signature over
  stale content).
- `_inbound_via_rg` no longer builds a second needle and then slices it away.

## 0.9.0 — 2026-08-30

Retrieval ladder: Git + Markdown stays source of truth. Accelerators are disposable.

### Added

- **ripgrep accelerator** for search and pack ([#58](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/58)). `pkc_search.py` uses `rg -l` as a
  candidate prefilter when `rg` is on PATH (or `PKC_RG_PATH` / `OKF_RG_PATH`).
  Ranking stays in Python, so scores match a full scan. `--no-rg` forces the
  linear walk. The `--rg` flag the docstring already promised now exists.
- **rg-backed reverse index** in `pkc_pack.py`. Inbound/backlink discovery is
  O(subgraph) when rg is present; otherwise the previous full scan. Parsed
  edges are cached for the duration of one `pack()` call.
- `/pkc-setup` skill + `scripts/pkc_setup.py` ([#59](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/59)). Detects python / rg / SQLite FTS5.
  May install ripgrep only with `--yes`. Never from a hook.
- `pkc_doctor.py` reports a **toolchain** section (rg found/missing, FTS5, index).
- **SQLite/FTS5 incremental index** ([#62](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/62)). `scripts/pkc_index.py`
  writes `knowledge/.pkc/index.sqlite` (gitignored). Search, pack inbound, and
  validate self-heal via mtime+size on every call. LIKE on a stored haystack is
  the default candidate prefilter so Python scores stay identical to a scan.
  `--engine fts` is the FTS5 MATCH opt-in. `--no-index` / `PKC_NO_INDEX=1`
  fall through to rg then scan. `/pkc-index` skill for status/refresh/drop.

### Notes

- Ruby rewrite: closed-won't-do ([#60](https://github.com/SpillwaveSolutions/project-knowledge-capture/issues/60)). Dual implementations drift; the bottleneck is
  the full-bundle rescan, not the language. Escalation is rg → SQLite FTS5
  index → okfcli, not a second runtime.
- Retrieval ladder locked in [`docs/designs/retrieval-ladder.md`](docs/designs/retrieval-ladder.md).
  Git + Markdown stays source of truth; `**/.pkc/index.sqlite*` is gitignored.

## 0.8.1 — 2026-08-24

- Noun-ownership migration guide:
  [`docs/user_guide/noun-ownership-migration.md`](docs/user_guide/noun-ownership-migration.md)
  (TicketLink CLI move, received work types, catalogs this pack owns).

## 0.8.0 — 2026-08-24

### Added

- **Noun ownership.** PKC now owns project-memory nouns including work types
  previously parked in okf-plugin: `TicketLink`, `DecisionRecord`, `Feature`,
  `Epic`, `Story`, `Task`, `Subtask`, `Bug`, `Branch`, `Project`, plus
  `Playbook`, `Runbook`, `Reference`.
- `scripts/pkc_ticket_link.py` — WikiTicket / GitHub Issues → TicketLink
  (moved from okf-plugin).
- JSON schemas for the new nouns under `schemas/okf-concepts/`.
- README noun table lists every type this plugin supports.

### Changed

- Catalog and ContextPack stay in okf-plugin. PKC wraps packs with a token
  budget; it does not own those types.

## 0.7.4

- Three-host hooks: Codex + Cursor-native when Claude hooks exist.


## 0.7.3 — 2026-08-17

- **Cursor host.** `.cursor-plugin/plugin.json` (Cursor Plugins) plus `.cursor/rules/second-brain.mdc`. Docs: `docs/CURSOR.md`. `docs/GROK_BOT.md` now covers Grok Bot spawning Cursor cloud agents.
- Host manifests (`.claude-plugin`, `.codex-plugin`, Grok marketplace)
  now match root `plugin.json` **0.7.2**. Claude Code was still labeled 0.7.1.

## 0.7.2 — 2026-08-16

- ContextPack token budget matches second-brain-core 0.3.3: default 1/4 of
  `SECOND_BRAIN_WINDOW_TOKENS` (128000 → 32000). Override with `--max-tokens`
  or `SECOND_BRAIN_PACK_MAX_TOKENS`.
- Pack is **fail-closed** when the rendered subgraph exceeds the budget. `--write`
  is skipped. Node clip (`--max-nodes` / `--tiny`) is not a token budget.
- **Bodies off** unless that node is the pack root. Neighbors keep title, type,
  path, and frontmatter `description` only.
- Auto-inject (`pkc_auto_context`) uses the same gate; over-budget stays silent.

## 0.7.1 — unreleased


### Added
- **Required identity on every knowledge write.** `--author` or
  `SECOND_BRAIN_IDENTITY` is fail-closed. Successful created/updated writes
  stamp `author` on the concept and emit a `WriteEvent` under `write-events/`.
  Wired through capture, materialize, pr_capture, adr_import, promote,
  action_items, thread, and transcript. Matches the second-brain-core
  `resolve_author` / `emit_write_event` pattern.

## 0.7.0 — unreleased

### Added
- **First-class work items.** `Epic`, `Story`, `Task`, `Subtask`, `Bug`, and
  `Branch` map to their own catalogs. Materialize still writes `TicketLink` for
  compatibility and now also writes the specialized type. A work item with
  `branch:` also upserts a `Branch` node.
- **Per-type recommended fields** come from the shared schema pack
  (`x-recommended`). Existing bundles still validate with zero errors.
- **Shared OKF concept schemas.** `schemas/okf-concepts/` plus `pkc_validate.py` now loads the okf-plugin BaseConcept pack (required: `type` + `title` only). Soft by default. `truth_state` accepts the DEKC values `historical` and `proposed` in addition to `current|snapshot|superseded|archived`.
- **TicketLink `kind=bug` refinement.** Warns (does not error) when a bug ticket has no structural link to a Module/Package/Release/CodeChange and no `branch`.
- **Project type** maps to `projects/` (not a catalog — no index rewrite).
- **Auto-context injection.** A `UserPromptSubmit` hook (`scripts/pkc_auto_context.py`) injects a Feature's tiny pack when the prompt names one. Detection is a `features/` path that exists and is `type: Feature`, or a 26-char ULID matching a Feature's `worklog_id`; a path wins over a ULID, since it is what the human actually typed. Gated by `pkc.pack.auto_inject_on_feature` (default true) and `pkc.enabled`.
- **Multi-host bindings + write isolation.** Root Agent Plugins 1.0 `plugin.json`, `.codex-plugin`, `docs/GROK_BOT.md`, `docs/LANG_CHAIN_DEEP_AGENTS.md`, `docs/ISOLATION.md`, `docs/ONBOARDING.md`, host wrappers, and `scripts/brain_session.py` / `pkc-session`. Concurrent writers read `main` and write `brain/<actor>/<session-id>`. Public tests use fictional lumenfield-detector / northstar-console only.


  `UserPromptSubmit` is the only hook whose output reaches the model *before* the turn runs, which is why detection lives there — a `PostToolUse` hook fires after Claude has already decided what to read.


### Fixed
- **`pkc_pack` could not see a concept that pointed at the seed.** `extract_edges` read only the current node's outbound links, so a Risk, an Acceptance criterion, or anything authored by hand or by a sibling plugin against the same bundle stayed invisible from the Feature it named. The capture helpers papered over this by writing an inverse edge back onto the target, which covers only the concepts those helpers create. `pack()` now builds a reverse index once per call and walks both directions. Each edge keeps the direction it was authored in, so both renderers draw the true arrow unchanged.

  The index is built from `iter_concepts()`, which already skips `index.md`, `log.md` and `packs/`. That exclusion is load-bearing, not tidiness: every concept is listed by its catalog index, so following those inbound edges would pull whole directories into every pack and crowd out the knowledge the seed actually relates to. On `sample-knowledge` the 2-hop pack goes from 5 nodes to 14 — with the catalogs left in it was 18 nodes, 4 of them generated listings.

- **A materialize run that rendered nothing still appended to `log.md`.** `append_log` ran unconditionally, so the incremental path short-circuited every concept on its fingerprint and then wrote a log line saying so. A git diff for a run that did no work, which is the exact churn the fingerprint exists to prevent. The log line is now skipped when every row is `unchanged`. A `refused` write still logs — a blocked write is worth a record.

  `catalogs_touched()` had the same flaw and now filters to `created` and `updated`, but it was never a *diff*: `refresh_catalog_index` preserves an existing `timestamp`, so it rewrote every catalog index with identical bytes. That cost is wasted I/O proportional to the number of catalogs on a run that touched nothing, not a dirty tree.

  CI asserted `0 created` and then that nothing was *rendered*. Neither could see this, because both read the JSON report rather than the bundle. The new step commits the bundle, re-runs, and fails on a non-empty `git status --porcelain` — which names the offending file.

- **The CI compile list had drifted five scripts behind.** `.github/workflows/ci.yml` hand-listed the scripts to `py_compile` and never gained `digest`, `release_notes`, `thread`, `federate`, or `adr_import` — all shipped in 0.4.0, none compiled by CI since. Both CI and `npm run typecheck` now glob `scripts/pkc_*.py`, as `tools/ci-local.sh` always did.

### Notes
- **Silence is the hook's contract.** A `UserPromptSubmit` hook's stdout becomes model context on every turn, so every failure path — no match, no bundle, no config, malformed stdin — exits 0 printing nothing. Both halves have tests and a CI step; the silent half is the one a regression breaks invisibly.
- The prompt field is named `prompt` in the hooks reference and `user_prompt` in the plugin-dev skill. The script reads both rather than betting on one.
- No mermaid in the injected pack: a diagram costs tokens the model cannot act on any better than the edge list printed beside it.

## 0.6.0 — 2026-08-10

Seven fixes, found by running this plugin alongside `system-architecture-capture`
and `data-engineering-knowledge-capture` against a single shared bundle.

### Fixed

- **Frontmatter round-trip doubled backslash escaping.** `_fmt_scalar` escaped
  backslashes and quotes; `_scalar` stripped only the surrounding quotes. Every
  write-modify-write cycle re-escaped already-escaped text, so a script editing
  one field corrupted every quoted string in the file. Self-concealing: reading
  back with the same parser returned a value that looked correct, so the damage
  lived only in the bytes on disk. (#32)

- **A bracketed concept title dropped the catalog edge, at both renderers.**
  `[AREA] Thing` rendered as `[[AREA] Thing](/cat/x.md)`, which the graph
  reader's link regex cannot match — a *missing* edge rather than a broken one,
  which `validate` does not report. Both `ensure_catalog_index` and
  `refresh_catalog_index` interpolated the title raw; they now share one escape
  helper. This half needs the matching reader change to take effect: escaping
  does not rescue a reader whose label class is `[^\]]+`. (#31)

- **`refresh_catalog_index` accepted any catalog name**, so a caller could drive
  this renderer over a sibling plugin's catalog. It now refuses catalogs this
  plugin does not declare. This alone does *not* stabilise a shared bundle — for
  a catalog two plugins both declare it passes in both. (#34)

- **`resolve_knowledge_root` fell through to `sample-knowledge/` in silence.**
  The order is documented; the gap was that only `pkc_materialize` announced
  which bundle it used. It now names the intended and actual root on stderr.
  This repo ships a `sample-knowledge/`, so a capture run inside a clone wrote
  there. The configured root still wins whenever it is usable. (#33)

- **`append_log` lost concurrent updates.** Whole-file read-modify-write with no
  synchronisation, and `pkc-curate.sh` fires a catalog refresh from a
  `PostToolUse` hook on every edit. Takes an advisory `flock` on the target file
  itself, so no sidecar `.lock` is left in the bundle. `O_APPEND` is not usable:
  entries are inserted under today's heading mid-file. (#37)

### Added

- **`write_concept(..., create_only=True)`.** `merge` protects frontmatter,
  never the body — correct for re-capture, and the reason a scaffolding pass
  re-run after enrichment flattens concepts back to stubs. Default behaviour
  unchanged and now pinned by a test. (#35)

### Changed

- **`write_concept` now returns `"refused"` for a `truth_state` barrier**,
  distinct from `"skipped"`. Previously a rejected write was indistinguishable
  from a byte-identical no-op, so a caller reported success having written
  nothing. **Breaking**: the documented return contract, the test that pinned
  it, and `pkc_materialize`'s counts all move with it. CI's `0 created`
  assertion is unaffected — identical content still returns `"skipped"`. This
  mirrors the existing `unchanged` / `skipped` split, which `CLAUDE.md` already
  calls load-bearing. (#36)


## 0.5.0 — 2026-08-06

Two new concept types. Minor bump: the plugin tree gains types, templates, and capture subcommands.

### Added
- **`Risk` concept type** (`risks/`) — what could go wrong, with a `severity` of low/medium/high/critical. New relations `exposes` (Risk → Feature) and `mitigates` (Decision → Risk).
- **`Acceptance` concept type** (`acceptance/`) — one atomic, checkable condition for calling a Feature done, linked by `satisfies` to the Feature and `verified_by` to whatever proves it.
- `pkc_capture.py risk` and `pkc_capture.py acceptance`, plus `templates/risk.md` and `templates/acceptance.md`.
- Both types on the sample auth chain, so they are covered by validate, doctor, search, and the golden pack like every other type.
- `concept_ref()` in `pkc_common.py` — normalizes a concept reference that may be an absolute path, a relative path, or a bare title.
- **Incremental materialize is now verifiable.** Fingerprint short-circuits report a distinct `unchanged` action, separate from `write_concept()`'s `skipped`. CI asserts every action is `unchanged` on a second run.
- `tools/ci-local.sh` and `npm run ci` — 19 steps mirroring both CI workflows.

### Fixed
- **Relative concept paths were mangled.** Ten call sites did `t if t.startswith("/") else f"/{dir}/{slugify(t)}.md"`; `slugify` strips `/` and `.`, so `--decides features/user-auth.md` produced `/features/featuresuser-authmd.md`. All sites now use `concept_ref()`. Affects `--decides`, `--informs`, `--links-to`, `--for`, `--originates-from`, `--blocks`, and `pkc_pr_capture`'s `--implements`.
- Capture warns on stderr when an inverse-edge target does not exist, instead of dropping the edge silently.

### Notes
- **Edge direction is not symmetric.** `Decision --mitigates--> Risk`, never the reverse. `--mitigated-by` therefore writes its edge on the decision.
- **`pack()` walks outbound edges only**, so a concept pointing at a Feature does not appear in that Feature's pack unless the Feature points back. `capture_acceptance` writes the inverse `Feature --verified_by--> Acceptance` for this reason. The general fix — a reverse index in `pack()` — is tracked, not shipped.
- The golden auth pack grows from 9 to 12 nodes. The tiny pack now sits exactly on its 8-node ceiling.
- Stories still open under the v0.5.0 milestone (agent auto-context injection, MCP server mode) were re-milestoned to **v0.6.0** rather than left claiming a shipped version.
- GitHub Actions resumed producing runs during this release, after the blackout recorded in 0.4.2. This release is verified by both CI and `npm run ci`.

## 0.4.2 — 2026-08-06

Documentation release. No plugin code changed.

### Added
- **Six wiki pages**, each with a source of truth in `docs/`:
  - `User-Guide` — install, the 20 commands grouped by intent, context packs, concept types, typed edges, privacy, troubleshooting
  - `CLI-Reference` — every script's flags, extracted from each script's own `--help`
  - `Plugin-Guide` — packaging and extension: the skill/command/script split, `${CLAUDE_PLUGIN_ROOT}`, hook rules, adding a capability or concept type
  - `Design-Doc` — architecture and the four decisions that shape it
  - `Code-Walkthrough` — a read-the-code tour with line citations computed against the tree
  - `Worklog-Spec` — how this repo runs WikiTicket SDD
- `tools/wiki-publish.py` — the wiki publisher. The wiki-publish skill describes the ledger rules but ships no implementation. Placed in `tools/` rather than `scripts/` deliberately: `scripts/` ships inside the plugin, and a wiki publisher is repo tooling.

### Fixed
- `docs/worklog-spec.md` used `doc_type: spec`, which is not in the IA schema (valid: plan, roadmap, roadmap-snapshot, status, design, adr, guide). Re-keyed as `guide/worklog-spec`.

### Known gap
- **GitHub Actions produced no workflow runs for this release, or for v0.4.1.** The last run was 2026-08-05 18:59 UTC; PRs #21, #22, and #23 each have zero check-runs despite Actions being enabled and both workflows `active`. The cause appears to be org-level and is not visible from this repository.

  Both releases were verified by running the CI suite locally instead — unit tests, `py_compile` over every script, validate and doctor on `sample-knowledge`, the golden pack assertions, materialize idempotency, and `commit-msg` over every commit in each PR. All passed. This is self-reported rather than independently verified, and is recorded here rather than left in a terminal.

  Related: `merge-when-green.sh` treats *no checks* as *all checks green*. PR #22 merged that way. Worth a guard.

## 0.4.1 — 2026-08-06

### Added
- **Incremental materialize** — materialized concepts carry `source_fingerprint`, a hash of only the worklog fields that reach the rendered output. A matching fingerprint short-circuits before the frontmatter and body are built, so unchanged items never reach `write_concept()`. Re-materialize is now O(changed work) instead of O(all work).
- `adapters/github/adapter` — the GitHub ticket adapter, so `worklog sync` can push work items to GitHub Issues. worklog's own `init.sh` scaffolds `bin/` and `hooks/` but not `adapters/`.
- `docs/vision.md` — themes, brainstorm, non-goals, and how to contribute an idea.

### Changed
- **This repo now runs WikiTicket SDD on itself.** `bin/`, git hooks via `core.hooksPath`, a `.work/` event log, and CI invariants. `pkc_materialize.py` is exercised against a real fold instead of only a four-item fixture.
- **`docs/roadmap.md` is generated** from `.work/` by `bin/worklog roadmap-render` and is read-only for humans. Its narrative half moved to `docs/vision.md`; the shipped table was dropped as a duplicate of this changelog.
- `CLAUDE.md` rewritten for accuracy: the zero-dependency mini-YAML parser, the `write_concept()` merge and `truth_state` contract, `--repo`/`--bundle` resolution order, and the `source_fingerprint` contract.
- `AGENTS.md` carries the work-tracking policy as a real file, not a symlink — the Claude and Grok hosts get deliberately different content.

### Notes
- Upgrade path is one migration pass: a bundle written before this release has no fingerprint, so the first materialize updates each concept once and every run after that skips.
- Contributors: commits no longer land on `main`, and every commit message must reference a 26-char ULID or `#123`. Both enforced by git hooks and by CI on pull requests.

## 0.4.0 — 2026-08-04

### Added
- `pkc_search.py` / `/pkc-search` — full-text AND search with ranked hits
- `pkc_digest.py` / `/pkc-digest` — weekly/daily brief + needs-verification queue
- `pkc_release_notes.py` / `/pkc-release-notes` — notes from Release/Feature/CodeChange edges
- `pkc_thread.py` / `/pkc-capture-thread` — Slack/Discord paste → Meeting/Discovery
- `pkc_federate.py` / `/pkc-federate` — multi-repo read-only roots + cross-search
- `pkc_adr_import.py` / `/pkc-import-adr` — MADR/adr-tools → DecisionRecords
- Preview: Search + Digest views
- Federation config schema + example
- Sample digest + release-notes packs
- 24 unit tests

## 0.3.0 — 2026-08-04

### Added
- Doctor, Assumption/Question, scrub, transcript, PR capture, tiny packs, mermaid, config schema

## 0.2.0 — 2026-08-04

### Added
- Context packs, validate, action-item bridge, curate hook, CI, golden pack, roadmap

## 0.1.0 — 2026-08-03

### Added
- Dual-host plugin, core capture/materialize skills, sample chain, templates
