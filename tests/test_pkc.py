#!/usr/bin/env python3
"""Plain-assert tests for PKC helpers (no pytest required)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import re
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pkc_common import (  # noqa: E402
    CATALOGS,
    add_typed_link,
    dump_frontmatter,
    append_log,
    emit_write_event,
    ensure_bundle,
    ensure_catalog_index,
    refresh_catalog_index,
    resolve_author,
    resolve_knowledge_root,
    iter_concepts,
    parse_frontmatter,
    path_for_type,
    slugify,
    write_concept,
    write_knowledge,
)

AUTHOR = "claude-code/lumenfield-detector"



class TestFrontmatterRoundTrip(unittest.TestCase):
    """parse(dump(x)) == x.

    Regression: `_fmt_scalar` escaped backslashes and quotes on write, `_scalar`
    stripped only the surrounding quotes on read. Every write-modify-write cycle
    re-escaped already-escaped text, doubling the backslash count each pass, so
    a script that edited one field corrupted every quoted string in the file.
    Self-concealing too: reading back with the same parser looked correct.
    """

    VALUES = ['[{"a":"b"}]', "back\\slash", 'quote"inside', 'both\\"mixed', ":colon", "plain"]

    def test_single_round_trip_is_identity(self):
        for v in self.VALUES:
            with self.subTest(value=v):
                fm = {"type": "Concept", "title": "T", "v": v}
                self.assertEqual(parse_frontmatter(dump_frontmatter(fm))[0]["v"], v)

    def test_repeated_round_trips_do_not_grow(self):
        fm = {"type": "Concept", "title": "T", "sources_json": '[{"a":"b"}]'}
        first = None
        for _ in range(5):
            text = dump_frontmatter(fm)
            line = [l for l in text.splitlines() if l.startswith("sources_json")][0]
            if first is None:
                first = line
            self.assertEqual(line, first, "escaping grew across a round trip")
            fm, _ = parse_frontmatter(text)


class TestWriteConceptModes(unittest.TestCase):
    def test_create_only_does_not_touch_an_existing_body(self):
        """`merge` protects frontmatter, never the body. Right for re-capture,
        catastrophic for a scaffolding pass re-run after enrichment."""
        with tempfile.TemporaryDirectory() as td:
            b = Path(td)
            ensure_bundle(b)
            fm = {"type": "Decision", "title": "X"}
            write_concept(b, "decisions/x.md", fm, "# X\n\nEnriched body\n")
            _, action = write_concept(b, "decisions/x.md", fm, "# X\n\nStub\n",
                                      create_only=True)
            self.assertEqual(action, "exists")
            self.assertIn("Enriched body", (b / "decisions" / "x.md").read_text(encoding="utf-8"))

    def test_default_still_replaces_the_body(self):
        with tempfile.TemporaryDirectory() as td:
            b = Path(td)
            ensure_bundle(b)
            fm = {"type": "Decision", "title": "X"}
            write_concept(b, "decisions/x.md", fm, "# X\n\nOld\n")
            _, action = write_concept(b, "decisions/x.md", fm, "# X\n\nNew\n")
            self.assertEqual(action, "updated")


class TestAppendLog(unittest.TestCase):
    def test_entries_are_not_lost(self):
        with tempfile.TemporaryDirectory() as td:
            b = Path(td)
            ensure_bundle(b)
            for i in range(6):
                append_log(b, f"entry {i}")
            body = (b / "log.md").read_text(encoding="utf-8")
        for i in range(6):
            self.assertIn(f"entry {i}", body)

    def test_no_sidecar_lock_file_is_left_in_the_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            b = Path(td)
            ensure_bundle(b)
            append_log(b, "one")
            self.assertEqual(list(b.glob("*.lock")), [])


class TestCatalogIndex(unittest.TestCase):
    """Both renderers must escape, and neither may touch a foreign catalog."""

    STRICT = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
    AWARE = re.compile(r"\[((?:\\.|\[[^\[\]]*\]|[^\]])+)\]\(([^)]+)\)")

    def _concept(self, bundle, title):
        (bundle / "decisions").mkdir(exist_ok=True)
        (bundle / "decisions" / "x.md").write_text(
            f"---\ntype: Decision\ntitle: {title}\n---\n\n# X\n", encoding="utf-8")

    def _line(self, body):
        return [l for l in body.splitlines() if l.startswith("- [")][0]

    def test_refresh_escapes_bracketed_title(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td)
            ensure_bundle(bundle)
            self._concept(bundle, "[AREA] Thing")
            refresh_catalog_index(bundle, "decisions")
            line = self._line((bundle / "decisions" / "index.md").read_text(encoding="utf-8"))
        self.assertIn(r"\[AREA\]", line, f"label not escaped: {line!r}")
        self.assertEqual(self.AWARE.findall(line)[0][1], "/decisions/x.md")
        # Escaping alone does not rescue a `[^\]]+` reader — that class has no
        # notion of an escape. This half depends on the reader change landing.
        self.assertFalse(self.STRICT.findall(line))

    def test_ensure_escapes_too(self):
        """The second site. Patching only refresh_catalog_index leaves
        first-time catalog creation emitting the broken form."""
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td)
            ensure_bundle(bundle)
            self._concept(bundle, "[AREA] Thing")
            (bundle / "decisions" / "index.md").unlink(missing_ok=True)
            ensure_catalog_index(bundle, "decisions")
            body = (bundle / "decisions" / "index.md").read_text(encoding="utf-8")
        lines = [l for l in body.splitlines() if l.startswith("- [")]
        if lines:                       # ensure_catalog_index lists entries here
            self.assertIn(r"\[AREA\]", lines[0], f"label not escaped: {lines[0]!r}")

    def test_yaml_scalar_titles_render_as_text(self):
        """`title: 421` parses as an int. Both renderers used to call
        str.replace on it and abort the whole catalog refresh."""
        cases = {
            "integer": ("421", "421"),
            "boolean": ("false", "False"),
            "date-like": ("2026-08-31", "2026-08-31"),
            "zero": ("0", "0"),
        }
        for renderer in (refresh_catalog_index, ensure_catalog_index):
            with self.subTest(renderer=renderer.__name__):
                with tempfile.TemporaryDirectory() as td:
                    bundle = Path(td)
                    ensure_bundle(bundle)
                    decisions = bundle / "decisions"
                    decisions.mkdir(exist_ok=True)
                    for slug, (yaml_title, _expected) in cases.items():
                        (decisions / f"{slug}.md").write_text(
                            f"---\ntype: Decision\ntitle: {yaml_title}\n---\n\n# {yaml_title}\n",
                            encoding="utf-8",
                        )
                    (decisions / "index.md").unlink(missing_ok=True)
                    renderer(bundle, "decisions")
                    index = (decisions / "index.md").read_text(encoding="utf-8")
                for slug, (_yaml_title, expected) in cases.items():
                    self.assertIn(f"- [{expected}](/decisions/{slug}.md)", index)

    def test_refuses_a_catalog_this_plugin_does_not_declare(self):
        self.assertNotIn("lakehouses", CATALOGS)
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td)
            ensure_bundle(bundle)
            foreign = bundle / "lakehouses"
            foreign.mkdir()
            marker = "- [Untouched](/lakehouses/a.md) \u00b7 annotated\n"
            (foreign / "index.md").write_text(marker, encoding="utf-8")
            refresh_catalog_index(bundle, "lakehouses")
            self.assertEqual((foreign / "index.md").read_text(encoding="utf-8"), marker)


class TestResolveKnowledgeRoot(unittest.TestCase):
    def test_configured_root_wins_when_initialized(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            for name in ("knowledge", "sample-knowledge"):
                (repo / name).mkdir()
                (repo / name / "index.md").write_text("# x\n", encoding="utf-8")
            self.assertEqual(resolve_knowledge_root(repo).name, "knowledge")

    def test_falls_back_only_when_intended_root_is_not_a_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "knowledge").mkdir()          # exists, but no index.md
            (repo / "sample-knowledge").mkdir()
            (repo / "sample-knowledge" / "index.md").write_text("# x\n", encoding="utf-8")
            self.assertEqual(resolve_knowledge_root(repo).name, "sample-knowledge")


def mtimes(bundle: Path) -> dict[str, int]:
    """Concept path -> mtime_ns. Uses iter_concepts so the generated catalog
    indexes and log.md stay out. They no longer churn on an unchanged run --
    see test_rerun_leaves_whole_bundle_identical, which covers them by hash."""
    return {str(p.relative_to(bundle)): p.stat().st_mtime_ns for p in iter_concepts(bundle)}
from pkc_capture import capture_decision, capture_meeting  # noqa: E402
from pkc_materialize import main as materialize_main  # noqa: E402


class TestSlugify(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(slugify("Use JWT for Session!"), "use-jwt-for-session")

    def test_empty(self):
        self.assertEqual(slugify("???"), "untitled")


class TestWriteConcept(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ensure_bundle(self.tmp, "Test")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_create_and_idempotent_skip(self):
        rel = path_for_type("Feature", "demo")
        fm = {
            "type": "Feature",
            "title": "Demo",
            "description": "d",
            "timestamp": "2026-08-03T00:00:00Z",
            "stable_timestamp": True,
        }
        _, a1 = write_concept(self.tmp, rel, dict(fm), "# Demo\n")
        self.assertEqual(a1, "created")
        _, a2 = write_concept(self.tmp, rel, dict(fm), "# Demo\n")
        self.assertEqual(a2, "skipped")

    def test_truth_state_skip(self):
        rel = "decisions/frozen.md"
        write_concept(
            self.tmp,
            rel,
            {
                "type": "DecisionRecord",
                "title": "Frozen",
                "description": "x",
                "timestamp": "2026-01-01T00:00:00Z",
                "truth_state": "snapshot",
                "status": "accepted",
            },
            "# Frozen\n",
            merge=False,
        )
        _, action = write_concept(
            self.tmp,
            rel,
            {
                "type": "DecisionRecord",
                "title": "Frozen",
                "description": "changed",
                "timestamp": "2026-08-03T00:00:00Z",
                "truth_state": "current",
                "status": "accepted",
            },
            "# Changed\n",
        )
        # Was "skipped", which made a refusal indistinguishable from a no-op.
        self.assertEqual(action, "refused")
        text = (self.tmp / rel).read_text(encoding="utf-8")
        self.assertIn("snapshot", text)
        self.assertNotIn("# Changed", text)


class TestCapture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ensure_bundle(self.tmp, "Test")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_meeting_with_decision(self):
        results = capture_meeting(
            self.tmp,
            author=AUTHOR,
            title="Auth design",
            date="2026-08-03",
            attendees=["rick"],
            notes="We picked JWT.",
            decisions=["Use JWT for session management"],
        )
        paths = {r[0] for r in results}
        self.assertTrue(any(p.startswith("meetings/") for p in paths))
        self.assertTrue(any(p.startswith("decisions/") for p in paths))
        meet = next(p for p, _ in results if p.startswith("meetings/"))
        fm, _ = parse_frontmatter((self.tmp / meet).read_text(encoding="utf-8"))
        self.assertEqual(fm["type"], "Meeting")
        self.assertTrue(fm.get("links"))

    def test_decision_links(self):
        results = capture_decision(
            self.tmp,
            author=AUTHOR,
            title="Use JWT",
            context="scale",
            decision="JWT",
            consequences="refresh needed",
            decides=["user-authentication"],
        )
        rel = results[0][0]
        fm, body = parse_frontmatter((self.tmp / rel).read_text(encoding="utf-8"))
        self.assertEqual(fm["type"], "DecisionRecord")
        self.assertTrue(any(l.get("rel") == "decides" for l in fm.get("links") or []))
        self.assertIn("user-authentication", body)


class TestLink(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ensure_bundle(self.tmp, "Test")
        write_concept(
            self.tmp,
            "features/a.md",
            {"type": "Feature", "title": "A", "description": "a", "timestamp": "2026-08-03T00:00:00Z"},
            "# A\n",
            merge=False,
        )
        write_concept(
            self.tmp,
            "decisions/b.md",
            {
                "type": "DecisionRecord",
                "title": "B",
                "description": "b",
                "timestamp": "2026-08-03T00:00:00Z",
                "status": "accepted",
            },
            "# B\n",
            merge=False,
        )

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_add_link(self):
        action = add_typed_link(self.tmp / "decisions/b.md", "/features/a.md", "decides")
        self.assertEqual(action, "created")
        action2 = add_typed_link(self.tmp / "decisions/b.md", "/features/a.md", "decides")
        self.assertEqual(action2, "exists")


class TestMaterialize(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bundle = self.tmp / "knowledge"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_fold_materialize(self):
        fold = ROOT / "tests" / "fixtures" / "fold.json"
        rc = materialize_main(
            [
                "--repo",
                str(self.tmp),
                "--bundle",
                "knowledge",
                "--fold",
                str(fold),
                "--include",
                "features,tickets",
                "--author",
                AUTHOR,
            ]
        )
        self.assertEqual(rc, 0)
        features = list((self.bundle / "features").glob("*.md"))
        features = [p for p in features if p.name != "index.md"]
        tickets = [p for p in (self.bundle / "tickets").glob("*.md") if p.name != "index.md"]
        # epic + story → 2 features; epic + story + task → 3 tickets; cancelled skipped
        self.assertEqual(len(features), 2)
        self.assertEqual(len(tickets), 3)
        # idempotent
        rc2 = materialize_main(
            [
                "--repo",
                str(self.tmp),
                "--bundle",
                "knowledge",
                "--fold",
                str(fold),
                "--include",
                "features,tickets",
                "--author",
                AUTHOR,
            ]
        )
        self.assertEqual(rc2, 0)
        features2 = [p for p in (self.bundle / "features").glob("*.md") if p.name != "index.md"]
        self.assertEqual(len(features2), 2)

    def test_dry_run_leaves_existing_bundle_byte_for_byte_unchanged(self):
        fold = self.tmp / "fold.json"
        existing = {
            "id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "title": "Existing task",
            "level": "task",
            "kind": "ops",
            "status": "todo",
        }
        fold.write_text(json.dumps({"items": [existing]}), encoding="utf-8")
        self.assertEqual(
            materialize_main(
                [
                    "--repo", str(self.tmp), "--bundle", "knowledge",
                    "--fold", str(fold), "--include", "tickets", "--author", AUTHOR,
                ]
            ),
            0,
        )

        def snapshot_tree():
            return {
                str(path.relative_to(self.tmp)): (
                    "dir" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
                )
                for path in sorted(self.tmp.rglob("*"))
            }

        before = snapshot_tree()
        self.assertTrue(any(path.endswith("/index.md") for path in before))
        self.assertIn("knowledge/log.md", before)
        self.assertTrue(any("knowledge/write-events/" in path for path in before))
        self.assertTrue(any(path.endswith(".md") and "/tasks/" in path for path in before))

        fold.write_text(
            json.dumps(
                {
                    "items": [
                        {**existing, "title": "Updated existing task"},
                        {
                            "id": "01ARZ3NDEKTSV4RRFFQ69G5FAW",
                            "title": "Preview-only task",
                            "level": "task",
                            "kind": "ops",
                            "status": "todo",
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        before = snapshot_tree()

        json_out = io.StringIO()
        with contextlib.redirect_stdout(json_out):
            rc = materialize_main(
                [
                    "--repo", str(self.tmp), "--bundle", "knowledge",
                    "--fold", str(fold), "--include", "tickets", "--author", AUTHOR,
                    "--dry-run", "--json",
                ]
            )
        self.assertEqual(rc, 0)
        report = json.loads(json_out.getvalue())
        self.assertTrue(report["dry_run"])
        actions = {result["action"] for result in report["results"]}
        self.assertIn("would_update", actions)
        self.assertIn("would_create", actions)
        self.assertTrue(all(result["planned"] for result in report["results"]))
        self.assertEqual(before, snapshot_tree())

        text_out = io.StringIO()
        with contextlib.redirect_stdout(text_out):
            rc = materialize_main(
                [
                    "--repo", str(self.tmp), "--bundle", "knowledge",
                    "--fold", str(fold), "--include", "tickets", "--author", AUTHOR,
                    "--dry-run",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("Dry run: no changes applied", text_out.getvalue())
        self.assertIn("[would_create", text_out.getvalue())
        self.assertEqual(before, snapshot_tree())


class TestIncrementalMaterialize(unittest.TestCase):
    """Unchanged worklog items must be skipped without re-rendering the concept."""

    ITEM = {
        "id": "01KTEST000000000000000INCR",
        "title": "Incremental demo",
        "level": "story",
        "kind": "feature",
        "status": "todo",
        "body": "Original body.",
        "updated_at": "2026-08-05T00:00:00Z",
    }

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bundle = self.tmp / "knowledge"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_fold(self, item):
        """Materialize a one-item fold; returns the parsed --json report."""
        fold = self.tmp / "fold.json"
        fold.write_text(json.dumps([item]), encoding="utf-8")
        out = self.tmp / "report.json"
        with out.open("w") as fh, contextlib.redirect_stdout(fh):
            rc = materialize_main(
                ["--repo", str(self.tmp), "--bundle", "knowledge", "--json",
                 "--fold", str(fold), "--include", "features,tickets",
                 "--author", AUTHOR]
            )
        self.assertEqual(rc, 0)
        return json.loads(out.read_text())["results"]

    def feature_file(self):
        hits = [p for p in (self.bundle / "features").glob("*.md") if p.name != "index.md"]
        self.assertEqual(len(hits), 1, hits)
        return hits[0]

    def test_records_source_fingerprint(self):
        self.run_fold(dict(self.ITEM))
        fm, _ = parse_frontmatter(self.feature_file().read_text(encoding="utf-8"))
        self.assertTrue(fm.get("source_fingerprint"), "concept must record the item fingerprint")

    def test_unchanged_item_skips_without_rendering(self):
        self.run_fold(dict(self.ITEM))
        import pkc_materialize

        calls = []
        original = pkc_materialize.write_knowledge

        def counting(*args, **kwargs):
            calls.append(args[1])
            return original(*args, **kwargs)

        pkc_materialize.write_knowledge = counting
        try:
            self.run_fold(dict(self.ITEM))
        finally:
            pkc_materialize.write_knowledge = original
        self.assertEqual(calls, [], "unchanged item must not reach write_knowledge")

    def test_changed_field_rerenders(self):
        self.run_fold(dict(self.ITEM))
        before = parse_frontmatter(self.feature_file().read_text(encoding="utf-8"))[0]
        changed = {**self.ITEM, "title": "Incremental demo", "body": "Rewritten body."}
        self.run_fold(changed)
        after_text = self.feature_file().read_text(encoding="utf-8")
        after = parse_frontmatter(after_text)[0]
        self.assertNotEqual(before.get("source_fingerprint"), after.get("source_fingerprint"))
        self.assertIn("Rewritten body.", after_text)

    def test_rerun_reports_unchanged_not_skipped(self):
        """Short-circuited items report `unchanged`, distinct from `skipped`.

        Neither mtimes nor `0 created` can prove incremental materialize
        works: write_concept() already declined to write byte-identical
        content before the fingerprint existed, so both were true either
        way. A distinct action label is the only signal visible from
        outside the process -- which is what CI needs.
        """
        self.run_fold(dict(self.ITEM))
        report = self.run_fold(dict(self.ITEM))
        actions = {r["action"] for r in report}
        self.assertEqual(actions, {"unchanged"}, f"expected all unchanged, got {actions}")

    def test_rerun_touches_no_files(self):
        """Guards write_concept's byte-compare, NOT the fingerprint skip.

        This passes with the fingerprint short-circuit removed -- verified.
        Kept because it catches a different regression: materialize starting
        to rewrite files whose content did not change.
        """
        self.run_fold(dict(self.ITEM))
        before = mtimes(self.bundle)
        self.assertTrue(before, "expected concepts on disk after the first run")
        self.run_fold(dict(self.ITEM))
        self.assertEqual(before, mtimes(self.bundle), "re-materialize rewrote files")

    def test_rerun_leaves_whole_bundle_identical(self):
        """A run that renders nothing must produce no diff at all.

        Wider than test_rerun_touches_no_files, which uses iter_concepts and
        so cannot see the two files that actually churned: every catalog
        index.md and log.md were rewritten on every run, including runs where
        each item short-circuited on its fingerprint.
        """

        def digest():
            return {
                str(p.relative_to(self.bundle)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(self.bundle.rglob("*"))
                if p.is_file()
            }

        self.run_fold(dict(self.ITEM))
        before = digest()
        self.assertIn("log.md", before, "expected a log line from the first run")
        report = self.run_fold(dict(self.ITEM))
        self.assertEqual({r["action"] for r in report}, {"unchanged"})
        self.assertEqual(before, digest(), "no-op materialize dirtied the bundle")

    def test_changed_item_still_refreshes_catalog_and_log(self):
        """The churn fix must not silence a run that did write something."""
        self.run_fold(dict(self.ITEM))
        log_before = (self.bundle / "log.md").read_text(encoding="utf-8")
        self.run_fold({**self.ITEM, "body": "Rewritten body."})
        log_after = (self.bundle / "log.md").read_text(encoding="utf-8")
        self.assertNotEqual(log_before, log_after, "a real write must reach log.md")
        index = (self.bundle / "features" / "index.md").read_text(encoding="utf-8")
        self.assertIn("Incremental demo", index)


class TestConceptRef(unittest.TestCase):
    """Capture flags accept a path or a bare name; slugify must not eat paths."""

    def test_absolute_path_passes_through(self):
        from pkc_common import concept_ref

        self.assertEqual(concept_ref("/features/x.md", "features"), "/features/x.md")

    def test_relative_path_is_not_slugified(self):
        from pkc_common import concept_ref

        # the bug: slugify("features/user-auth.md") -> "featuresuser-authmd"
        self.assertEqual(
            concept_ref("features/user-authentication.md", "decisions"),
            "/features/user-authentication.md",
        )

    def test_bare_name_lands_in_the_default_dir(self):
        from pkc_common import concept_ref

        self.assertEqual(
            concept_ref("User Authentication", "features"), "/features/user-authentication.md"
        )

    def test_bare_name_with_md_suffix_is_treated_as_a_path(self):
        from pkc_common import concept_ref

        self.assertEqual(concept_ref("x.md", "features"), "/x.md")


class TestRiskAndAcceptance(unittest.TestCase):
    """Risk and Acceptance are first-class concepts, not free-form Markdown."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ensure_bundle(self.tmp, "Test")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_types_map_to_their_own_catalogs(self):
        self.assertEqual(path_for_type("Risk", "x"), "risks/x.md")
        self.assertEqual(path_for_type("Acceptance", "x"), "acceptance/x.md")
        self.assertEqual(path_for_type("Epic", "x"), "epics/x.md")
        self.assertEqual(path_for_type("Story", "x"), "stories/x.md")
        self.assertEqual(path_for_type("Task", "x"), "tasks/x.md")
        self.assertEqual(path_for_type("Subtask", "x"), "subtasks/x.md")
        self.assertEqual(path_for_type("Bug", "x"), "bugs/x.md")
        self.assertEqual(path_for_type("Branch", "x"), "branches/x.md")

    def test_new_relations_are_known(self):
        from pkc_common import DEFAULT_RELATIONS

        for rel in ("mitigates", "exposes", "child_of", "on_branch", "affects"):
            self.assertIn(rel, DEFAULT_RELATIONS)

    def test_ensure_bundle_creates_both_catalogs(self):
        for cat in ("risks", "acceptance"):
            self.assertTrue((self.tmp / cat / "index.md").is_file(), cat)

    def test_capture_risk_writes_a_valid_concept(self):
        from pkc_capture import capture_risk

        write_concept(
            self.tmp,
            "decisions/use-jwt-for-session.md",
            {"type": "DecisionRecord", "title": "Use JWT", "description": "d",
             "timestamp": "2026-08-03T00:00:00Z", "status": "accepted"},
            "# Use JWT\n",
            merge=False,
        )

        results = capture_risk(
            self.tmp,
            author=AUTHOR,
            title="Token replay after logout",
            statement="A stolen access token stays valid until it expires.",
            severity="high",
            exposes=["features/user-authentication.md"],
            mitigated_by=["decisions/use-jwt-for-session.md"],
        )
        rel, action = results[0]
        self.assertEqual(action, "created")
        fm, body = parse_frontmatter((self.tmp / rel).read_text(encoding="utf-8"))
        self.assertEqual(fm["type"], "Risk")
        self.assertEqual(fm["severity"], "high")
        self.assertIn(
            ("exposes", "/features/user-authentication.md"),
            {(l["rel"], l["target"]) for l in fm["links"]},
        )
        self.assertIn("stolen access token", body)
        # the mitigation edge belongs on the decision, pointing back at the risk
        dfm, _ = parse_frontmatter(
            (self.tmp / "decisions/use-jwt-for-session.md").read_text(encoding="utf-8")
        )
        self.assertIn(
            ("mitigates", f"/{rel}"), {(l["rel"], l["target"]) for l in dfm["links"]}
        )

    def test_capture_acceptance_writes_a_valid_concept(self):
        from pkc_capture import capture_acceptance

        write_concept(
            self.tmp,
            "features/user-authentication.md",
            {"type": "Feature", "title": "Auth", "description": "d",
             "timestamp": "2026-08-03T00:00:00Z"},
            "# Auth\n",
            merge=False,
        )

        results = capture_acceptance(
            self.tmp,
            author=AUTHOR,
            title="Session expires within 15 minutes",
            criterion="An access token is rejected 15 minutes after issue.",
            satisfies="features/user-authentication.md",
            verified_by=["code/pr-12-jwt-middleware.md"],
        )
        rel, action = results[0]
        self.assertEqual(action, "created")
        fm, _ = parse_frontmatter((self.tmp / rel).read_text(encoding="utf-8"))
        self.assertEqual(fm["type"], "Acceptance")
        rels = {(l["rel"], l["target"]) for l in fm["links"]}
        self.assertIn(("satisfies", "/features/user-authentication.md"), rels)
        self.assertIn(("verified_by", "/code/pr-12-jwt-middleware.md"), rels)
        # pack() now reads inbound edges too, so `satisfies` alone would make
        # the criterion reachable. The inverse edge stays because `verified_by`
        # is a distinct typed edge the Feature genuinely asserts, not a
        # workaround for the traversal.
        ffm, _ = parse_frontmatter(
            (self.tmp / "features/user-authentication.md").read_text(encoding="utf-8")
        )
        self.assertIn(
            ("verified_by", f"/{rel}"), {(l["rel"], l["target"]) for l in ffm["links"]}
        )

    def test_captures_are_idempotent(self):
        from pkc_capture import capture_risk

        kw = dict(author=AUTHOR, title="Same risk", statement="Same statement.")
        self.assertEqual(capture_risk(self.tmp, **kw)[0][1], "created")
        self.assertEqual(capture_risk(self.tmp, **kw)[0][1], "skipped")


class TestSampleKnowledge(unittest.TestCase):
    def test_chain_files_exist(self):
        sk = ROOT / "sample-knowledge"
        required = [
            "index.md",
            "meetings/2026-08-03-auth-design.md",
            "experiments/jwt-vs-cookie.md",
            "decisions/use-jwt-for-session.md",
            "features/user-authentication.md",
        ]
        for rel in required:
            self.assertTrue((sk / rel).is_file(), rel)
        fm, _ = parse_frontmatter((sk / "decisions/use-jwt-for-session.md").read_text())
        rels = { (l.get("rel"), l.get("target")) for l in fm.get("links") or [] }
        self.assertIn(("decides", "/features/user-authentication.md"), rels)
        self.assertIn(("originates_from", "/meetings/2026-08-03-auth-design.md"), rels)


from pkc_pack import (  # noqa: E402
    PackBudgetError,
    finalize_markdown,
    finalize_summary,
    main as main_pack,
    pack,
    resolve_concept,
)
from pkc_validate import validate_bundle  # noqa: E402
from pkc_action_items import extract_action_items  # noqa: E402


class TestValidate(unittest.TestCase):
    def test_sample_passes(self):
        errors, warnings = validate_bundle(ROOT / "sample-knowledge")
        self.assertEqual(errors, [], errors)

    def test_dekc_truth_state_is_accepted(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "index.md").write_text("---\nokf_version: \"0.2\"\ntitle: t\n---\n", encoding="utf-8")
        feat = tmp / "features"
        feat.mkdir()
        (feat / "x.md").write_text(
            "---\ntype: Feature\ntitle: X\ndescription: d\ntimestamp: 2026-01-01T00:00:00Z\n"
            "truth_state: historical\n---\n# X\n",
            encoding="utf-8",
        )
        errors, warnings = validate_bundle(tmp)
        self.assertEqual(errors, [], errors)
        self.assertFalse(any("truth_state" in w for w in warnings), warnings)

    def test_bug_ticket_warns_without_target(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "index.md").write_text("---\nokf_version: \"0.2\"\ntitle: t\n---\n", encoding="utf-8")
        tickets = tmp / "tickets"
        tickets.mkdir()
        (tickets / "bug.md").write_text(
            "---\ntype: TicketLink\ntitle: crash\nkind: bug\nworklog_id: 01TEST\n---\n# crash\n",
            encoding="utf-8",
        )
        errors, warnings = validate_bundle(tmp)
        self.assertEqual(errors, [], errors)
        self.assertTrue(any("kind=bug" in w for w in warnings), warnings)

    def test_bug_type_warns_without_target(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "index.md").write_text("---\nokf_version: \"0.2\"\ntitle: t\n---\n", encoding="utf-8")
        bugs = tmp / "bugs"
        bugs.mkdir()
        (bugs / "crash.md").write_text(
            "---\ntype: Bug\ntitle: crash\nkind: bug\nworklog_id: 01TEST\n---\n# crash\n",
            encoding="utf-8",
        )
        errors, warnings = validate_bundle(tmp)
        self.assertEqual(errors, [], errors)
        self.assertTrue(any("Bug should link" in w for w in warnings), warnings)


class TestWorkItemMaterialize(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bundle = self.tmp / "knowledge"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_materialize_writes_typed_work_items_and_branch(self):
        fold = self.tmp / "fold.json"
        fold.write_text(
            json.dumps(
                [
                    {
                        "id": "01KTEST000000000000000EPIC",
                        "title": "Checkout platform",
                        "level": "epic",
                        "kind": "feature",
                        "status": "todo",
                    },
                    {
                        "id": "01KTEST000000000000000BUGX",
                        "title": "Timeout on pay",
                        "level": "task",
                        "kind": "bug",
                        "status": "todo",
                        "branch": "fix/pay-timeout",
                    },
                ]
            ),
            encoding="utf-8",
        )
        rc = materialize_main(
            [
                "--repo", str(self.tmp), "--bundle", "knowledge",
                "--fold", str(fold), "--include", "features,tickets",
                "--author", AUTHOR,
            ]
        )
        self.assertEqual(rc, 0)
        epics = [p for p in (self.bundle / "epics").glob("*.md") if p.name != "index.md"]
        bugs = [p for p in (self.bundle / "bugs").glob("*.md") if p.name != "index.md"]
        branches = [p for p in (self.bundle / "branches").glob("*.md") if p.name != "index.md"]
        tickets = [p for p in (self.bundle / "tickets").glob("*.md") if p.name != "index.md"]
        self.assertEqual(len(epics), 1)
        self.assertEqual(len(bugs), 1)
        self.assertEqual(len(branches), 1)
        self.assertEqual(len(tickets), 2)
        bfm, _ = parse_frontmatter(bugs[0].read_text(encoding="utf-8"))
        self.assertEqual(bfm["type"], "Bug")
        self.assertEqual(bfm["branch"], "fix/pay-timeout")
        rels = {l.get("rel") for l in bfm.get("links") or []}
        self.assertIn("on_branch", rels)
        br, _ = parse_frontmatter(branches[0].read_text(encoding="utf-8"))
        self.assertEqual(br["type"], "Branch")
        self.assertEqual(br["name"], "fix/pay-timeout")
        errors, _ = validate_bundle(self.bundle)
        self.assertEqual(errors, [], errors)



class TestPack(unittest.TestCase):
    def test_feature_pack_has_decision(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=2, max_nodes=20)
        self.assertGreaterEqual(result["node_count"], 5)
        types = {n["type"] for n in result["nodes"]}
        self.assertIn("DecisionRecord", types)
        self.assertIn("Meeting", types)


    def test_pack_reaches_a_concept_that_only_points_inbound(self):
        """The seed must see a concept that names it, without pointing back.

        pack() walked outbound links only, so anything authored by hand -- or
        by another plugin sharing the bundle -- stayed invisible from the seed
        unless the seed happened to name it too.
        """
        tmp = Path(tempfile.mkdtemp())
        try:
            bundle = tmp / "knowledge"
            (bundle / "features").mkdir(parents=True)
            (bundle / "decisions").mkdir(parents=True)
            (bundle / "index.md").write_text(
                "---\ntype: Index\ntitle: Bundle\nokf_version: 0.1\n---\n", encoding="utf-8"
            )
            # The Feature names nobody.
            (bundle / "features" / "lonely.md").write_text(
                "---\ntype: Feature\ntitle: Lonely feature\n---\n\nNo links.\n",
                encoding="utf-8",
            )
            # The Decision names the Feature. Nothing points back at it.
            (bundle / "decisions" / "admirer.md").write_text(
                "---\ntype: DecisionRecord\ntitle: Admiring decision\n"
                "links:\n  - target: /features/lonely.md\n    rel: implements\n---\n",
                encoding="utf-8",
            )
            seed = resolve_concept(bundle, "features/lonely.md")
            result = pack(bundle, seed, hops=1, max_nodes=8)
            paths = {n["path"] for n in result["nodes"]}
            self.assertIn("/decisions/admirer.md", paths, paths)
            # The edge keeps the direction it was authored in.
            self.assertIn(
                {
                    "from": "/decisions/admirer.md",
                    "to": "/features/lonely.md",
                    "rel": "implements",
                    "label": "lonely",
                },
                result["edges"],
            )
        finally:
            shutil.rmtree(tmp)

    def test_pack_ignores_catalog_and_generated_packs(self):
        """Every concept is listed by its catalog index, so following those
        inbound edges would pull whole directories into every pack."""
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=2, max_nodes=20)
        paths = {n["path"] for n in result["nodes"]}
        self.assertFalse(
            [p for p in paths if p.endswith("/index.md") or p.startswith("/packs/")],
            paths,
        )


class TestActionItems(unittest.TestCase):
    def test_extract_from_sample_meeting(self):
        text = (ROOT / "sample-knowledge/meetings/2026-08-03-auth-design.md").read_text()
        from pkc_common import parse_frontmatter
        _, body = parse_frontmatter(text)
        items = extract_action_items(body)
        self.assertGreaterEqual(len(items), 2)
        titles = " ".join(i["title"].lower() for i in items)
        self.assertIn("jwt", titles)


from pkc_doctor import doctor  # noqa: E402
from pkc_common import scrub_text  # noqa: E402
from pkc_transcript import normalize as normalize_transcript  # noqa: E402
from pkc_pr_capture import materialize_pr  # noqa: E402
from pkc_capture import capture_assumption, capture_question  # noqa: E402
import json


class TestDoctor(unittest.TestCase):
    def test_sample_doctor_runs(self):
        result = doctor(ROOT / "sample-knowledge", stale_days=90)
        self.assertIn("issues", result)
        self.assertGreaterEqual(result["node_count"], 8)
        kinds = {i["kind"] for i in result["issues"]}
        # open question should surface
        self.assertTrue("open_question" in kinds or any("question" in i["message"].lower() for i in result["issues"]))


class TestScrub(unittest.TestCase):
    def test_github_token(self):
        clean, labels = scrub_text("token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345 and a@b.com")
        self.assertNotIn("ghp_", clean)
        self.assertIn("[REDACTED", clean)


class TestTranscript(unittest.TestCase):
    def test_speaker_lines(self):
        raw = (ROOT / "tests/fixtures/transcript_speakers.txt").read_text()
        result = normalize_transcript(raw, title="T", date="2026-08-03")
        self.assertEqual(result["format"], "speaker_lines")
        self.assertIn("REDACTED", " ".join(result["redactions"]) or result["notes"])


class TestPRCapture(unittest.TestCase):
    def test_fixture_pr(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            ensure_bundle(tmp, "T")
            pr = json.loads((ROOT / "tests/fixtures/pr.json").read_text())
            rel, action = materialize_pr(tmp, pr, author=AUTHOR, implements=["user-authentication"])
            self.assertEqual(action, "created")
            self.assertTrue((tmp / rel).is_file())
        finally:
            shutil.rmtree(tmp)


class TestAssumptionQuestion(unittest.TestCase):
    def test_capture(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            ensure_bundle(tmp, "T")
            a = capture_assumption(tmp, author=AUTHOR, title="A1", statement="S", assumes_for=["feat"])
            q = capture_question(tmp, author=AUTHOR, title="Q1", question="Why?", blocks=["feat"])
            self.assertTrue(a[0][0].startswith("assumptions/"))
            self.assertTrue(q[0][0].startswith("questions/"))
        finally:
            shutil.rmtree(tmp)


class TestTinyPack(unittest.TestCase):
    def test_tiny_bounds(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=1, max_nodes=8)
        self.assertLessEqual(result["node_count"], 8)
        self.assertEqual(result["hops"], 1)


class TestPackTokenBudget(unittest.TestCase):
    def test_sample_finalize_reports_quarter_window(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=2, max_nodes=20)
        md, meta = finalize_markdown(result, include_mermaid=False)
        self.assertEqual(meta["window"], 128000)
        self.assertEqual(meta["budget"], 32000)
        self.assertLessEqual(meta["tokens"], meta["budget"])
        self.assertIn("Shaped by", md)  # root body
        self.assertNotIn("NEIGHBOR_BODY_MARKER", md)

    def test_bodies_off_unless_root(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            feat = tmp / "features"
            feat.mkdir()
            (tmp / "index.md").write_text("---\nokf_version: \"0.2\"\ntitle: t\n---\n", encoding="utf-8")
            (feat / "root.md").write_text(
                "---\ntype: Feature\ntitle: Lumenfield Root\n"
                "links:\n  - target: /features/neighbor.md\n    rel: related_to\n"
                "---\n# Lumenfield Root\n\nROOT_BODY_MARKER secret-of-root\n",
                encoding="utf-8",
            )
            (feat / "neighbor.md").write_text(
                "---\ntype: Feature\ntitle: Neighbor\n"
                "description: neighbor-frontmatter-only\n---\n"
                "# Neighbor\n\nNEIGHBOR_BODY_MARKER must-not-pack\n",
                encoding="utf-8",
            )
            result = pack(tmp, feat / "root.md", hops=1, max_nodes=8)
            md, _meta = finalize_markdown(result, include_mermaid=False)
            self.assertIn("ROOT_BODY_MARKER", md)
            self.assertNotIn("NEIGHBOR_BODY_MARKER", md)
            self.assertIn("neighbor-frontmatter-only", md)
        finally:
            shutil.rmtree(tmp)

    def test_over_budget_fails_closed(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            feat = tmp / "features"
            feat.mkdir()
            (tmp / "index.md").write_text("---\nokf_version: \"0.2\"\ntitle: t\n---\n", encoding="utf-8")
            fat = "# Fat Root\n\n" + ("word " * 400)
            (feat / "fat.md").write_text(
                "---\ntype: Feature\ntitle: Fat Root\n---\n" + fat,
                encoding="utf-8",
            )
            result = pack(tmp, feat / "fat.md", hops=0, max_nodes=1)
            with self.assertRaises(PackBudgetError) as ctx:
                finalize_markdown(result, include_mermaid=False, max_tokens=20)
            self.assertGreater(ctx.exception.tokens, ctx.exception.budget)
            self.assertEqual(ctx.exception.budget, 20)
            out = tmp / "should-not-exist.md"
            rc = main_pack(
                [
                    "features/fat.md",
                    "--repo",
                    str(tmp),
                    "--bundle",
                    str(tmp),
                    "--max-nodes",
                    "1",
                    "--hops",
                    "0",
                    "--max-tokens",
                    "20",
                    "--write",
                    str(out),
                    "--json",
                ]
            )
            self.assertNotEqual(rc, 0)
            self.assertFalse(out.exists())
        finally:
            shutil.rmtree(tmp)


class TestPackSummary(unittest.TestCase):
    def test_summary_has_card_fields_not_mermaid_or_bodies(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=1, max_nodes=8)
        md, meta = finalize_summary(result)
        self.assertIn("## Pack summary", md)
        self.assertIn("/features/user-authentication.md", md)
        self.assertIn("(`Feature`)", md)
        self.assertIn("Engine:", md)
        self.assertIn("Lead nodes:", md)
        self.assertIn("Edges:", md)
        self.assertNotIn("```mermaid", md)
        self.assertNotIn("flowchart", md)
        self.assertNotIn("## Nodes (ranked)", md)
        self.assertNotIn("## Graph", md)
        self.assertLessEqual(len(meta["lead_nodes"]), 8)
        self.assertGreaterEqual(len(meta["lead_nodes"]), 1)
        self.assertEqual(meta["edge_count"], len(result["edges"]))
        self.assertLessEqual(meta["tokens"], meta["budget"])
        self.assertIn("summary_markdown", meta)
        self.assertNotIn("Shaped by", md)

    def test_summary_seed_excerpt_optional(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=1, max_nodes=8)
        md, meta = finalize_summary(result, include_seed_excerpt=True)
        self.assertIn("Seed excerpt:", md)
        self.assertIn("Shaped by", md)
        self.assertIn("seed_excerpt", meta)
        off, _ = finalize_summary(result, include_seed_excerpt=False)
        self.assertNotIn("Seed excerpt:", off)

    def test_summary_cli_stdout(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main_pack(
                [
                    "features/user-authentication.md",
                    "--repo",
                    str(ROOT),
                    "--bundle",
                    "sample-knowledge",
                    "--tiny",
                    "--summary",
                ]
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("## Pack summary", out)
        self.assertNotIn("```mermaid", out)
        self.assertNotIn("## Nodes (ranked)", out)

    def test_summary_json_adds_fields_and_strips_bodies(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main_pack(
                [
                    "features/user-authentication.md",
                    "--repo",
                    str(ROOT),
                    "--bundle",
                    "sample-knowledge",
                    "--tiny",
                    "--summary",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertIn("summary_markdown", data)
        self.assertIn("lead_nodes", data)
        self.assertIn("edge_count", data)
        self.assertEqual(data["edge_count"], len(data["edges"]))
        self.assertIn("## Pack summary", data["summary_markdown"])
        self.assertNotIn("```mermaid", data["summary_markdown"])
        for n in data["nodes"]:
            self.assertFalse(n.get("body"))

    def test_summary_and_mermaid_exclusive(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main_pack(
                [
                    "features/user-authentication.md",
                    "--repo",
                    str(ROOT),
                    "--bundle",
                    "sample-knowledge",
                    "--summary",
                    "--mermaid",
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("mutually exclusive", err.getvalue())

    def test_summary_seed_excerpt_requires_summary(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main_pack(
                [
                    "features/user-authentication.md",
                    "--repo",
                    str(ROOT),
                    "--bundle",
                    "sample-knowledge",
                    "--summary-seed-excerpt",
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("requires --summary", err.getvalue())

    def test_summary_over_budget_fails_closed(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        result = pack(bundle, seed, hops=1, max_nodes=8)
        with self.assertRaises(PackBudgetError) as ctx:
            finalize_summary(result, max_tokens=1)
        self.assertGreater(ctx.exception.tokens, ctx.exception.budget)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main_pack(
                [
                    "features/user-authentication.md",
                    "--repo",
                    str(ROOT),
                    "--bundle",
                    "sample-knowledge",
                    "--tiny",
                    "--summary",
                    "--max-tokens",
                    "1",
                ]
            )
        self.assertNotEqual(rc, 0)
        self.assertIn("token budget", err.getvalue())


class TestKnowledgeRetrieverContract(unittest.TestCase):
    def test_agent_card_contract(self):
        text = (ROOT / "agents/knowledge-retriever.md").read_text(encoding="utf-8")
        self.assertIn("name: knowledge-retriever", text)
        self.assertIn("## Retrieval card", text)
        self.assertIn("retrieval-only", text.lower())
        self.assertIn("Do **not** capture", text)
        self.assertIn("Do **not** write knowledge nodes", text)

    def test_skill_forces_parent_to_spawn(self):
        text = (ROOT / "skills/pkc-retrieve/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("knowledge-retriever", text)
        self.assertIn("Do **not** run `pkc_search.py`", text)
        self.assertIn("architecture-retriever", text)


from pkc_search import render, search  # noqa: E402
from pkc_digest import collect as digest_collect  # noqa: E402
from pkc_release_notes import notes_for_release, load_nodes  # noqa: E402
from pkc_thread import normalize_thread  # noqa: E402
from pkc_federate import federated_search, list_roots  # noqa: E402
from pkc_adr_import import import_dir  # noqa: E402


class TestSearch(unittest.TestCase):
    def test_jwt_hits(self):
        hits, engine = search(ROOT / "sample-knowledge", "JWT", limit=10)
        self.assertGreaterEqual(len(hits), 1)
        self.assertIn(engine, {"index", "rg", "scan"})
        self.assertTrue(any("jwt" in h["title"].lower() or "jwt" in h["path"].lower() for h in hits))


class TestRankBM25(unittest.TestCase):
    """--rank bm25 + the schema-derived keyword field (pkc_rank, retrieval lab #344)."""

    def _bundle(self) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "index.md").write_text("---\nokf_version: 0.1\ntitle: T\n---\n")
        for d in ("meetings", "decisions", "features"):
            (tmp / d).mkdir()
        (tmp / "features/billing-export.md").write_text(
            "---\ntype: Feature\ntitle: Billing export\n---\n# Billing export\n"
        )
        (tmp / "meetings/m1.md").write_text(
            "---\ntype: Meeting\ntitle: Handoff planning\ndate: 2026-10-21\n"
            "attendees:\n  - dana-reyes\n  - omar-kale\n"
            "links:\n  - target: /features/billing-export.md\n    rel: about\n---\n"
            "# Handoff planning\nWe agreed who owns the export after the transition.\n"
        )
        (tmp / "decisions/d1.md").write_text(
            "---\ntype: DecisionRecord\ntitle: Use nightly batch\nstatus: accepted\n---\n"
            "# Use nightly batch\nRun the export as a nightly batch job.\n"
        )
        return tmp

    def test_keyword_field_has_schema_entities(self):
        import pkc_rank
        fm = {"type": "Meeting", "title": "Handoff planning", "date": "2026-10-21",
              "attendees": ["dana-reyes"]}
        titles = {"/features/billing-export.md": ("feature", "Billing export")}
        text = pkc_rank.keyword_text(fm, "", [{"target": "/features/billing-export.md", "rel": "about"}], titles)
        for word in ("meeting", "october", "2026-10-21", "dana", "handoff", "Billing export", "about"):
            self.assertIn(word, text)

    def test_or_semantics_finds_partial_match(self):
        b = self._bundle()
        # "standup" is in no note; AND ranking finds nothing, BM25 still ranks the meeting.
        self.assertEqual(search(b, "handoff standup dana", limit=5, rank="terms")[0], [])
        hits, _ = search(b, "handoff standup dana", limit=5, rank="bm25")
        self.assertEqual(hits[0]["path"], "/meetings/m1.md")

    def test_keyword_field_answers_date_and_people(self):
        b = self._bundle()
        hits, _ = search(b, "what did Omar agree in October", limit=5, rank="bm25")
        self.assertEqual(hits[0]["path"], "/meetings/m1.md")
        # Month names only exist in the keyword field (the note says 2026-10-21).
        none, _ = search(b, "October", limit=5, rank="bm25", keys_weight=0)
        self.assertEqual(none, [])
        some, _ = search(b, "October", limit=5, rank="bm25")
        self.assertEqual([h["path"] for h in some], ["/meetings/m1.md"])

    def test_exclude_and_type_filter(self):
        b = self._bundle()
        hits, _ = search(b, "export", limit=5, rank="bm25", exclude={"/meetings/m1.md"})
        self.assertNotIn("/meetings/m1.md", [h["path"] for h in hits])
        hits, _ = search(b, "export", limit=5, rank="bm25", types=["DecisionRecord"])
        self.assertEqual([h["path"] for h in hits], ["/decisions/d1.md"])

    def test_colon_in_unquoted_description_renders(self):
        b = self._bundle()
        (b / "meetings/m2.md").write_text(
            "---\ntype: Meeting\ntitle: Weekly sync\ndescription: Next meeting: Monday 10 AM\n---\nbody\n"
        )
        for rank in ("terms", "bm25"):
            hits, _ = search(b, "weekly sync", limit=5, rank=rank)
            self.assertIsInstance(hits[0]["description"], str)
            self.assertIn("Monday", hits[0]["description"])
            render(hits, "weekly sync")

    def test_cli_json(self):
        b = self._bundle()
        out = subprocess.run(
            [sys.executable, str(ROOT / "scripts/pkc_search.py"), "handoff", "--bundle", str(b),
             "--rank", "bm25", "--json"], capture_output=True, text=True, check=True)
        data = json.loads(out.stdout)
        self.assertEqual(data["results"][0]["path"], "/meetings/m1.md")


class TestDigest(unittest.TestCase):
    def test_digest_has_sections(self):
        data = digest_collect(ROOT / "sample-knowledge", days=3650)
        self.assertIn("recent", data)
        self.assertIn("open_questions", data)
        self.assertTrue(len(data["open_questions"]) >= 1)


class TestReleaseNotes(unittest.TestCase):
    def test_release_pack(self):
        nodes = load_nodes(ROOT / "sample-knowledge")
        releases = [p for p, n in nodes.items() if n["type"] == "Release"]
        self.assertTrue(releases)
        pack = notes_for_release(nodes, releases[0])
        self.assertIn("features", pack)


class TestThread(unittest.TestCase):
    def test_slack_fixture(self):
        raw = (ROOT / "tests/fixtures/thread_slack.txt").read_text()
        result = normalize_thread(raw, title="T")
        self.assertTrue(result["attendees"])
        self.assertTrue(result["redactions"] or "REDACTED" in result["notes"])


class TestFederate(unittest.TestCase):
    def test_remote_search(self):
        # write temp config pointing at fixture remote
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / ".pkc").mkdir()
            remote = ROOT / "tests/fixtures/remote-knowledge"
            (tmp / ".pkc" / "config.yml").write_text(
                f"pkc:\n  knowledge_root: knowledge\n  federation:\n    - name: remote\n      path: {remote}\n"
            )
            # local bundle
            ensure_bundle(tmp / "knowledge", "Local")
            roots = list_roots(tmp)
            self.assertTrue(any(r["name"] == "remote" and r["exists"] for r in roots))
            hits = federated_search(tmp, "caching", limit=10)
            self.assertTrue(any(h.get("federation") == "remote" for h in hits))
        finally:
            shutil.rmtree(tmp)


class TestAdrImport(unittest.TestCase):
    def test_import_fixture(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            ensure_bundle(tmp, "T")
            results = import_dir(tmp, ROOT / "tests/fixtures/adr", author=AUTHOR, dry_run=False)
            self.assertGreaterEqual(len(results), 1)
            self.assertTrue((tmp / results[0][0]).is_file())
        finally:
            shutil.rmtree(tmp)


from pkc_auto_context import detect_feature, build_injection  # noqa: E402

FEATURE_ULID = "01KZ75R1ZYFEZVPWDY73CK4P4N"


class TestAutoContext(unittest.TestCase):
    """A Feature named in a prompt pulls its tiny pack into context.

    Detection is deliberately narrow: only a `features/` path or a ULID that
    resolves to a concept of type Feature. Anything looser injects on prompts
    that never meant to ask about a Feature, and an injection nobody wanted is
    worse than none -- it costs context on every turn.
    """

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.bundle = self.repo / "knowledge"
        ensure_bundle(self.bundle, "Test")
        write_concept(
            self.bundle,
            "features/user-authentication.md",
            {
                "type": "Feature",
                "title": "User authentication",
                "description": "Sign-in with sessions",
                "timestamp": "2026-08-03T00:00:00Z",
                "worklog_id": FEATURE_ULID,
                "links": [{"target": "/decisions/use-jwt.md", "rel": "decided_by"}],
            },
            "# User authentication\n\nSessions expire in 15 minutes.\n",
            merge=False,
        )
        write_concept(
            self.bundle,
            "decisions/use-jwt.md",
            {
                "type": "DecisionRecord",
                "title": "Use JWT",
                "description": "d",
                "timestamp": "2026-08-03T00:00:00Z",
            },
            "# Use JWT\n",
            merge=False,
        )

    def tearDown(self):
        shutil.rmtree(self.repo)

    def _hook(self, prompt: str) -> str:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/pkc_auto_context.py")],
            input=json.dumps({"prompt": prompt, "cwd": str(self.repo)}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    # -- detection ------------------------------------------------------
    def test_detects_feature_path_in_prompt(self):
        for prompt in (
            "why did we pick JWT in features/user-authentication.md?",
            "look at `/features/user-authentication.md`",
            "recap features/user-authentication for me",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(
                    detect_feature(self.bundle, prompt),
                    "/features/user-authentication.md",
                )

    def test_detects_ulid_that_maps_to_a_feature(self):
        self.assertEqual(
            detect_feature(self.bundle, f"what is the story on {FEATURE_ULID}"),
            "/features/user-authentication.md",
        )

    def test_ignores_a_non_feature_concept(self):
        self.assertIsNone(detect_feature(self.bundle, "read decisions/use-jwt.md"))

    def test_ignores_a_ulid_with_no_concept(self):
        self.assertIsNone(
            detect_feature(self.bundle, "close 01KZ75R254CS97W8MNX9CV3SNF please")
        )

    def test_ignores_a_feature_path_that_does_not_exist(self):
        self.assertIsNone(detect_feature(self.bundle, "features/not-a-thing.md"))

    def test_ignores_a_prompt_with_no_reference(self):
        self.assertIsNone(detect_feature(self.bundle, "run the tests and fix what breaks"))

    # -- injection ------------------------------------------------------
    def test_injection_is_a_tiny_pack(self):
        text = build_injection(self.bundle, "/features/user-authentication.md")
        self.assertIn("User authentication", text)
        self.assertIn("Use JWT", text)  # one hop out
        self.assertIn("features/user-authentication.md", text)
        # A summary card, not the ranked pack: the parent never receives
        # neighbor bodies or a mermaid graph (retrieval-isolation rule).
        self.assertIn("## Pack summary", text)
        self.assertNotIn("## Nodes (ranked)", text)
        self.assertNotIn("flowchart", text)

    # -- the hook itself ------------------------------------------------
    def test_hook_emits_additional_context(self):
        out = json.loads(self._hook("recap features/user-authentication.md"))
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "UserPromptSubmit")
        self.assertIn("User authentication", spec["additionalContext"])

    def test_hook_is_silent_when_nothing_matches(self):
        self.assertEqual(self._hook("just run the tests").strip(), "")

    def test_hook_is_silent_when_gated_off(self):
        (self.repo / ".pkc").mkdir(exist_ok=True)
        (self.repo / ".pkc" / "config.yml").write_text(
            "pkc:\n  knowledge_root: knowledge\n  pack:\n    auto_inject_on_feature: false\n",
            encoding="utf-8",
        )
        self.assertEqual(self._hook("recap features/user-authentication.md").strip(), "")

    def test_hook_survives_garbage_on_stdin(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/pkc_auto_context.py")],
            input="not json at all",
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")


class TestRequiredIdentity(unittest.TestCase):
    """Wave C: write without identity fails; write with identity stamps + WriteEvent."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ensure_bundle(self.tmp, "T")
        self._saved_ident = __import__("os").environ.pop("SECOND_BRAIN_IDENTITY", None)
        self._saved_host = __import__("os").environ.pop("SECOND_BRAIN_HOST", None)

    def tearDown(self):
        import os
        if self._saved_ident is None:
            os.environ.pop("SECOND_BRAIN_IDENTITY", None)
        else:
            os.environ["SECOND_BRAIN_IDENTITY"] = self._saved_ident
        if self._saved_host is None:
            os.environ.pop("SECOND_BRAIN_HOST", None)
        else:
            os.environ["SECOND_BRAIN_HOST"] = self._saved_host
        shutil.rmtree(self.tmp)

    def test_resolve_author_fails_without_flag_or_env(self):
        with self.assertRaises(SystemExit) as ctx:
            resolve_author(None)
        self.assertEqual(ctx.exception.code, 1)
        with self.assertRaises(SystemExit):
            resolve_author("")
        with self.assertRaises(SystemExit):
            resolve_author("   ")

    def test_resolve_author_accepts_flag_or_env(self):
        self.assertEqual(resolve_author("grok-bot/northstar-console"), "grok-bot/northstar-console")
        import os
        os.environ["SECOND_BRAIN_IDENTITY"] = "claude-code/lumenfield-detector"
        self.assertEqual(resolve_author(None), "claude-code/lumenfield-detector")
        self.assertEqual(resolve_author("flag-wins"), "flag-wins")

    def test_capture_without_identity_raises(self):
        from pkc_capture import main as capture_main
        with self.assertRaises(SystemExit) as ctx:
            capture_main(
                [
                    "--repo", str(self.tmp), "--bundle", str(self.tmp),
                    "question", "--title", "Anon", "--question", "who wrote this?",
                ]
            )
        self.assertEqual(ctx.exception.code, 1)

    def test_write_stamps_author_and_emits_event(self):
        from pkc_capture import capture_question
        results = capture_question(
            self.tmp,
            author=AUTHOR,
            title="Who owns the write path?",
            question="Must every write carry an actor?",
        )
        rel, action = results[0]
        self.assertEqual(action, "created")
        fm, _ = parse_frontmatter((self.tmp / rel).read_text(encoding="utf-8"))
        self.assertEqual(fm.get("author"), AUTHOR)
        events = list((self.tmp / "write-events").glob("*.md"))
        events = [p for p in events if p.name != "index.md"]
        self.assertGreaterEqual(len(events), 1)
        ev_fm, ev_body = parse_frontmatter(events[-1].read_text(encoding="utf-8"))
        self.assertEqual(ev_fm.get("type"), "WriteEvent")
        self.assertEqual(ev_fm.get("author"), AUTHOR)
        self.assertIn(AUTHOR, ev_body)
        self.assertIn(rel, ev_body)

    def test_cli_capture_with_author_flag(self):
        from pkc_capture import main as capture_main
        rc = capture_main(
            [
                "--repo", str(self.tmp), "--bundle", str(self.tmp),
                "--author", "grok-bot/northstar-console",
                "assumption", "--title", "Identity is required",
                "--statement", "No anonymous writes.",
            ]
        )
        self.assertEqual(rc, 0)
        assumptions = [p for p in (self.tmp / "assumptions").glob("*.md") if p.name != "index.md"]
        self.assertEqual(len(assumptions), 1)
        fm, _ = parse_frontmatter(assumptions[0].read_text(encoding="utf-8"))
        self.assertEqual(fm.get("author"), "grok-bot/northstar-console")


class TestManifestVersions(unittest.TestCase):
    def test_host_labels_match_root_plugin_json(self):
        root_ver = json.loads((ROOT / "plugin.json").read_text())["version"]
        found = {"plugin.json": root_ver}
        for rel, path in (
            (".cursor-plugin/plugin.json", ("version",)),
        (".claude-plugin/plugin.json", ("version",)),
            (".codex-plugin/plugin.json", ("version",)),
            ("marketplace.json", ("plugins", 0, "version")),
            (".claude-plugin/marketplace.json", ("plugins", 0, "version")),
            (".grok-plugin/marketplace.json", ("plugins", 0, "version")),
        ):
            f = ROOT / rel
            if not f.exists():
                continue
            node = json.loads(f.read_text())
            for key in path:
                if isinstance(key, int):
                    node = node[key]
                else:
                    if key not in node:
                        node = None
                        break
                    node = node[key]
            if node is None:
                continue
            found[rel] = node
        self.assertEqual(len(set(found.values())), 1, f"version drift: {found}")


from pkc_common import find_rg, rg_list_files, toolchain_report  # noqa: E402
from pkc_search import candidate_files, search as search_bundle  # noqa: E402
from pkc_pack import pack as pack_bundle  # noqa: E402
from pkc_setup import main as setup_main  # noqa: E402
from pkc_doctor import doctor as doctor_bundle  # noqa: E402


FAKE_RG = ROOT / "tests/fixtures/fake_rg.py"


class TestRipgrepAccelerator(unittest.TestCase):
    """rg is optional. Ranking with a fake rg must match a full scan."""

    def setUp(self):
        self._saved = os.environ.get("PKC_RG_PATH")
        FAKE_RG.chmod(0o755)
        os.environ["PKC_RG_PATH"] = str(FAKE_RG)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("PKC_RG_PATH", None)
        else:
            os.environ["PKC_RG_PATH"] = self._saved

    def test_find_rg_honors_env(self):
        self.assertEqual(Path(find_rg()).resolve(), FAKE_RG.resolve())

    def test_find_rg_fails_closed_on_unusable_override(self):
        # A set-but-unusable override disables rg. It must not fall through to
        # PATH: operators and tests set it to turn rg off (research-graph rule).
        os.environ["PKC_RG_PATH"] = "/definitely/not/a/real/rg-binary"
        self.assertIsNone(find_rg())

    def test_titleless_stem_match_is_invisible_on_every_engine(self):
        # Filenames are not content. A concept with no `title` whose filename
        # matched the query used to be a scan and index hit but never an rg hit.
        tmp = Path(tempfile.mkdtemp())
        (tmp / "index.md").write_text('---\nokf_version: "0.2"\ntitle: t\n---\n', encoding="utf-8")
        (tmp / "features").mkdir()
        (tmp / "features" / "zebra-thing.md").write_text(
            "---\ntype: Feature\ndescription: nothing relevant\n---\n\nbody about giraffes\n",
            encoding="utf-8",
        )
        (tmp / "features" / "other.md").write_text(
            "---\ntype: Feature\ntitle: Zebra crossing\n---\n\nplain\n", encoding="utf-8"
        )
        scan, scan_engine = search_bundle(tmp, "zebra", use_rg=False, use_index=False, rank="terms")
        accel, rg_engine = search_bundle(tmp, "zebra", use_rg=True, use_index=False, rank="terms")
        indexed, idx_engine = search_bundle(tmp, "zebra", use_rg=False, use_index=True, rank="terms")
        self.assertEqual((scan_engine, rg_engine, idx_engine), ("scan", "rg", "index"))
        self.assertEqual([h["path"] for h in scan], ["/features/other.md"])
        for hits in (accel, indexed):
            self.assertEqual([h["path"] for h in hits], [h["path"] for h in scan])
            self.assertEqual([h["score"] for h in hits], [h["score"] for h in scan])

    def test_symlinked_bundle_agrees_across_engines(self):
        # Issue #85. rg prints resolved paths, so building the rel path against
        # an unresolved bundle raised ValueError and search() died outright.
        # /var -> /private/var on macOS does this to every tempfile bundle; a
        # symlinked checkout or a bind mount is the same shape on Linux, which
        # is why CI never saw it.
        real = Path(tempfile.mkdtemp())
        (real / "index.md").write_text('---\nokf_version: "0.2"\ntitle: t\n---\n', encoding="utf-8")
        (real / "features").mkdir()
        (real / "features" / "other.md").write_text(
            "---\ntype: Feature\ntitle: Zebra crossing\n---\n\nplain\n", encoding="utf-8"
        )
        link = Path(tempfile.mkdtemp()) / "via-symlink"
        link.symlink_to(real, target_is_directory=True)

        scan, scan_engine = search_bundle(link, "zebra", use_rg=False, use_index=False, rank="terms")
        accel, rg_engine = search_bundle(link, "zebra", use_rg=True, use_index=False, rank="terms")
        indexed, idx_engine = search_bundle(link, "zebra", use_rg=False, use_index=True, rank="terms")
        self.assertEqual((scan_engine, rg_engine, idx_engine), ("scan", "rg", "index"))
        self.assertEqual([h["path"] for h in scan], ["/features/other.md"])
        for hits in (accel, indexed):
            self.assertEqual([h["path"] for h in hits], [h["path"] for h in scan])

    def test_search_rg_matches_scan_ranking(self):
        bundle = ROOT / "sample-knowledge"
        scan, scan_engine = search_bundle(bundle, "JWT", limit=10, use_rg=False, use_index=False, rank="terms")
        accel, accel_engine = search_bundle(bundle, "JWT", limit=10, use_rg=True, use_index=False, rank="terms")
        self.assertGreaterEqual(len(scan), 1)
        self.assertEqual([h["path"] for h in scan], [h["path"] for h in accel])
        self.assertEqual([h["score"] for h in scan], [h["score"] for h in accel])
        self.assertEqual(accel_engine, "rg")
        self.assertEqual(scan_engine, "scan")

    def test_search_and_terms_intersect(self):
        bundle = ROOT / "sample-knowledge"
        files, engine = candidate_files(
            bundle, ["jwt", "zzzz-no-such-term"], use_rg=True, use_index=False
        )
        self.assertEqual(engine, "rg")
        self.assertEqual(files, [])

    def test_pack_rg_matches_scan_graph(self):
        bundle = ROOT / "sample-knowledge"
        seed = bundle / "features/user-authentication.md"
        scan = pack_bundle(bundle, seed, hops=2, max_nodes=20, use_rg=False, use_index=False)
        accel = pack_bundle(bundle, seed, hops=2, max_nodes=20, use_rg=True, use_index=False)
        self.assertEqual(scan["node_count"], accel["node_count"])
        self.assertEqual(
            sorted(n["path"] for n in scan["nodes"]),
            sorted(n["path"] for n in accel["nodes"]),
        )
        scan_edges = sorted((e["from"], e["to"], e["rel"]) for e in scan["edges"])
        accel_edges = sorted((e["from"], e["to"], e["rel"]) for e in accel["edges"])
        self.assertEqual(scan_edges, accel_edges)
        self.assertEqual(accel["reverse_index"], "rg")
        self.assertEqual(scan["reverse_index"], "scan")

    def test_inbound_pack_survives_a_symlink_aliased_bundle(self):
        """rg_list_files resolves its hits, so relative_to raised on an aliased
        bundle and the inbound edge was dropped — while the pack still reported
        `reverse_index: rg`.

        The symlink is built here rather than leaned on: mkdtemp yields the
        /var alias on macOS but a plain /tmp path on Linux, which made an
        alias-dependent test inert on CI — the platform this must not regress on.
        """
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        real = tmp / "real"
        real.mkdir()
        alias = tmp / "alias"
        alias.symlink_to(real, target_is_directory=True)
        ensure_bundle(real)
        self.assertNotEqual(alias.resolve(), alias)
        features = alias / "features"
        features.mkdir(exist_ok=True)
        (features / "root.md").write_text(
            "---\ntype: Feature\ntitle: Root\n---\n\n# Root\n", encoding="utf-8"
        )
        (features / "caller.md").write_text(
            "---\ntype: Feature\ntitle: Caller\nlinks:\n"
            "  - target: /features/root.md\n    rel: relates_to\n---\n\n# Caller\n",
            encoding="utf-8",
        )
        seed = features / "root.md"
        scan = pack_bundle(alias, seed, hops=1, max_nodes=8, use_rg=False, use_index=False)
        accel = pack_bundle(alias, seed, hops=1, max_nodes=8, use_rg=True, use_index=False)
        scan_paths = {n["path"] for n in scan["nodes"]}
        accel_paths = {n["path"] for n in accel["nodes"]}
        self.assertIn("/features/caller.md", scan_paths)
        self.assertEqual(scan_paths, accel_paths)
        self.assertEqual(accel["reverse_index"], "rg")

    def test_doctor_reports_toolchain(self):
        report = doctor_bundle(ROOT / "sample-knowledge")
        self.assertIn("toolchain", report)
        self.assertTrue(report["toolchain"]["rg"]["found"])
        self.assertIn("fts5", report["toolchain"]["sqlite"])
        self.assertIn("index", report)
        self.assertTrue(report["index"]["fts5"])

    def test_setup_check_does_not_install(self):
        rc = setup_main(["--check", "--json"])
        self.assertEqual(rc, 0)

    def test_setup_install_without_yes_exits_2(self):
        # find_rg falls through to shutil.which("rg") after a missing override,
        # so this test is red on any machine that has rg — including after a
        # successful `/pkc-setup`. Empty PATH and restore via addCleanup.
        saved_path = os.environ.get("PATH", "")
        saved_rg = os.environ.get("PKC_RG_PATH")
        os.environ["PKC_RG_PATH"] = "/definitely/not/a/real/rg-binary"
        os.environ["PATH"] = ""

        def restore() -> None:
            os.environ["PATH"] = saved_path
            if saved_rg is None:
                os.environ.pop("PKC_RG_PATH", None)
            else:
                os.environ["PKC_RG_PATH"] = saved_rg

        self.addCleanup(restore)
        rc = setup_main(["--install-rg"])
        self.assertEqual(rc, 2)


class TestSqliteIndex(unittest.TestCase):
    """Rung 2: incremental SQLite index is a disposable accelerator."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "index.md").write_text(
            '---\nokf_version: "0.2"\ntitle: t\n---\n', encoding="utf-8"
        )
        (self.tmp / "log.md").write_text("# log\n", encoding="utf-8")
        feat = self.tmp / "features"
        feat.mkdir()
        (feat / "index.md").write_text(
            "---\ntype: Catalog\ntitle: Features\n---\n", encoding="utf-8"
        )
        (feat / "auth.md").write_text(
            "---\n"
            "type: Feature\n"
            "title: JWT auth\n"
            "description: login with JWT refresh\n"
            "tags: [auth, jwt]\n"
            "timestamp: 2026-01-01T00:00:00Z\n"
            "links:\n"
            "  - target: /decisions/use-jwt.md\n"
            "    rel: decided_by\n"
            "---\n"
            "# JWT auth\n\nSee [use jwt](/decisions/use-jwt.md).\n",
            encoding="utf-8",
        )
        dec = self.tmp / "decisions"
        dec.mkdir()
        (dec / "index.md").write_text(
            "---\ntype: Catalog\ntitle: Decisions\n---\n", encoding="utf-8"
        )
        (dec / "use-jwt.md").write_text(
            "---\n"
            "type: DecisionRecord\n"
            "title: Use JWT\n"
            "description: signed tokens\n"
            "timestamp: 2026-01-01T00:00:00Z\n"
            "links:\n"
            "  - target: /features/auth.md\n"
            "    rel: decides\n"
            "---\n"
            "# Use JWT\n",
            encoding="utf-8",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_refresh_then_noop(self):
        from pkc_index import refresh

        first = refresh(self.tmp, force=True)
        self.assertIsNotNone(first)
        self.assertTrue(first.ok)
        self.assertEqual(first.parsed, 2)
        second = refresh(self.tmp)
        self.assertEqual(second.parsed, 0)
        self.assertEqual(second.unchanged, 2)

    def test_search_index_matches_scan(self):
        scan, scan_engine = search_bundle(
            self.tmp, "JWT", use_index=False, use_rg=False
        , rank="terms")
        idx, idx_engine = search_bundle(
            self.tmp, "JWT", use_index=True, use_rg=False
        , rank="terms")
        self.assertEqual(idx_engine, "index")
        self.assertEqual(scan_engine, "scan")
        self.assertGreaterEqual(len(scan), 1)
        self.assertEqual([h["path"] for h in scan], [h["path"] for h in idx])
        self.assertEqual([h["score"] for h in scan], [h["score"] for h in idx])

    def test_pack_index_matches_scan(self):
        seed = self.tmp / "features/auth.md"
        scan = pack_bundle(
            self.tmp, seed, hops=2, max_nodes=20, use_rg=False, use_index=False
        )
        idx = pack_bundle(
            self.tmp, seed, hops=2, max_nodes=20, use_rg=False, use_index=True
        )
        self.assertEqual(idx["reverse_index"], "index")
        self.assertEqual(scan["reverse_index"], "scan")
        self.assertEqual(
            sorted(n["path"] for n in scan["nodes"]),
            sorted(n["path"] for n in idx["nodes"]),
        )
        self.assertEqual(
            sorted((e["from"], e["to"], e["rel"]) for e in scan["edges"]),
            sorted((e["from"], e["to"], e["rel"]) for e in idx["edges"]),
        )

    def test_validate_index_matches_scan(self):
        err_s, warn_s = validate_bundle(self.tmp, use_index=False)
        err_i, warn_i = validate_bundle(self.tmp, use_index=True)
        self.assertEqual(err_s, err_i)
        self.assertEqual(warn_s, warn_i)

    def test_touch_reparses_one_file(self):
        from pkc_index import refresh

        refresh(self.tmp, force=True)
        target = self.tmp / "features/auth.md"
        target.write_text(target.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
        stats = refresh(self.tmp)
        self.assertEqual(stats.parsed, 1)
        self.assertEqual(stats.unchanged, 1)

    def test_delete_drops_row(self):
        from pkc_index import refresh, status

        refresh(self.tmp, force=True)
        (self.tmp / "decisions/use-jwt.md").unlink()
        stats = refresh(self.tmp)
        self.assertEqual(stats.deleted, 1)
        self.assertEqual(status(self.tmp)["nodes"], 1)

    def test_schema_mismatch_rebuilds(self):
        import sqlite3
        from pkc_index import index_path, refresh

        refresh(self.tmp, force=True)
        con = sqlite3.connect(str(index_path(self.tmp)))
        con.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', '0')"
        )
        con.commit()
        con.close()
        stats = refresh(self.tmp)
        self.assertTrue(stats.rebuilt)
        self.assertEqual(stats.parsed, 2)

    def test_cold_build_skips_per_file_fts_deletes(self):
        """Cold/rebuild upserts pass is_new=True so DELETE FROM fts is skipped."""
        import sqlite3
        import pkc_index
        from pkc_index import index_path, refresh

        calls: list[tuple[str, bool]] = []
        orig = pkc_index._upsert_node

        def wrapped(con, bundle, rel, path, *, is_new=False, sig=None):
            calls.append((rel, is_new))
            return orig(con, bundle, rel, path, is_new=is_new, sig=sig)

        with mock.patch("pkc_index._upsert_node", wrapped):
            stats = refresh(self.tmp, force=True)
        self.assertTrue(stats.ok)
        self.assertEqual(stats.parsed, 2)
        self.assertTrue(calls)
        self.assertTrue(all(is_new for _, is_new in calls))
        con = sqlite3.connect(str(index_path(self.tmp)))
        nodes = int(con.execute("SELECT COUNT(*) FROM nodes").fetchone()[0])
        fts = int(con.execute("SELECT COUNT(*) FROM fts").fetchone()[0])
        con.close()
        self.assertEqual(nodes, 2)
        self.assertEqual(fts, 2)

    def test_incremental_update_still_deletes_old_fts_row(self):
        import sqlite3
        import pkc_index
        from pkc_index import index_path, refresh

        refresh(self.tmp, force=True)
        target = self.tmp / "features/auth.md"
        target.write_text(
            target.read_text(encoding="utf-8") + "\nmore jwt\n", encoding="utf-8"
        )
        calls: list[tuple[str, bool]] = []
        orig = pkc_index._upsert_node

        def wrapped(con, bundle, rel, path, *, is_new=False, sig=None):
            calls.append((rel, is_new))
            return orig(con, bundle, rel, path, is_new=is_new, sig=sig)

        with mock.patch("pkc_index._upsert_node", wrapped):
            stats = refresh(self.tmp)
        self.assertEqual(stats.parsed, 1)
        self.assertEqual(calls, [("/features/auth.md", False)])
        con = sqlite3.connect(str(index_path(self.tmp)))
        fts = int(con.execute("SELECT COUNT(*) FROM fts").fetchone()[0])
        con.close()
        self.assertEqual(fts, 2)

    def test_fts_update_does_not_duplicate_rows(self):
        from pkc_index import open_graph

        with open_graph(self.tmp, force=True) as graph:
            first = [p.as_posix() for p in graph.candidates(["jwt"], engine="fts")]
        self.assertGreaterEqual(len(first), 1)
        target = self.tmp / "features/auth.md"
        target.write_text(
            target.read_text(encoding="utf-8") + "\nmore jwt\n", encoding="utf-8"
        )
        with open_graph(self.tmp) as graph:
            paths = [p.as_posix() for p in graph.candidates(["jwt"], engine="fts")]
        self.assertEqual(len(paths), len(set(paths)))

    def test_index_candidates_do_not_walk_universe(self):
        from pkc_index import refresh

        refresh(self.tmp, force=True)

        def boom(*_a, **_k):
            raise AssertionError("iter_concepts must not run on the index path")

        with mock.patch("pkc_search.iter_concepts", boom):
            files, engine = candidate_files(
                self.tmp, ["jwt"], use_index=True, use_rg=False
            )
        self.assertEqual(engine, "index")
        self.assertGreaterEqual(len(files), 1)

    def test_index_candidates_honor_prefix_without_scan(self):
        from pkc_index import refresh

        refresh(self.tmp, force=True)
        files, engine = candidate_files(
            self.tmp, ["jwt"], path_prefix="features/", use_index=True, use_rg=False
        )
        self.assertEqual(engine, "index")
        rels = ["/" + p.relative_to(self.tmp).as_posix() for p in files]
        self.assertTrue(rels)
        self.assertTrue(all(r.startswith("/features/") for r in rels))
        self.assertTrue(any(r.endswith("/auth.md") for r in rels))


class TestPrdJourney(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ensure_bundle(self.tmp, "Test")
        self.spec = json.loads(
            (ROOT / "tests/fixtures/prd-journey.json").read_text(encoding="utf-8")
        )

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_types_and_relations_are_known(self):
        from pkc_common import DEFAULT_RELATIONS

        self.assertEqual(path_for_type("Persona", "operator"), "personas/operator.md")
        self.assertEqual(path_for_type("UserJourney", "x"), "journeys/x.md")
        self.assertEqual(path_for_type("JourneyStage", "x"), "journey-stages/x.md")
        self.assertEqual(path_for_type("Scenario", "x"), "scenarios/x.md")
        self.assertEqual(path_for_type("UserStory", "x"), "user-stories/x.md")
        for rel in (
            "for_persona",
            "covers",
            "stage_of",
            "realized_by",
            "derived_from",
            "implements_step",
            "traces_to",
            "has_scenario",
            "golden_thread_for",
            "illustrates",
        ):
            self.assertIn(rel, DEFAULT_RELATIONS)

    def test_prd_links_journey_to_feature_epic_and_story(self):
        from pkc_prd import capture_prd

        first = capture_prd(self.tmp, author=AUTHOR, spec=self.spec)
        self.assertTrue(any(action == "created" for _, action in first))
        second = capture_prd(self.tmp, author=AUTHOR, spec=self.spec)
        self.assertTrue(second)
        self.assertTrue(all(action == "skipped" for _, action in second), second)

        def links(rel_path):
            fm, _ = parse_frontmatter((self.tmp / rel_path).read_text(encoding="utf-8"))
            return fm["type"], {(item["rel"], item["target"]) for item in fm.get("links") or []}

        typ, rels = links("journeys/finish-a-signed-in-task.md")
        self.assertEqual(typ, "UserJourney")
        self.assertIn(("for_persona", "/personas/operator.md"), rels)
        self.assertIn(("covers", "/journey-stages/establish-a-session.md"), rels)
        self.assertIn(("has_scenario", "/scenarios/session-reaches-its-limit.md"), rels)

        typ, rels = links("journey-stages/establish-a-session.md")
        self.assertEqual(typ, "JourneyStage")
        self.assertIn(("realized_by", "/features/user-authentication.md"), rels)
        self.assertIn(("stage_of", "/journeys/finish-a-signed-in-task.md"), rels)

        typ, rels = links("features/user-authentication.md")
        self.assertEqual(typ, "Feature")
        self.assertIn(("derived_from", "/journey-stages/establish-a-session.md"), rels)

        typ, rels = links("user-stories/session-expires-on-its-own.md")
        self.assertEqual(typ, "UserStory")
        self.assertIn(("implements_step", "/journey-stages/establish-a-session.md"), rels)
        self.assertIn(("traces_to", "/requirements/secure-session-tokens.md"), rels)
        self.assertIn(("maps_to", "/stories/session-expires-on-its-own.md"), rels)

        typ, rels = links("epics/establish-a-session.md")
        self.assertEqual(typ, "Epic")
        self.assertIn(("derived_from", "/journey-stages/establish-a-session.md"), rels)

        typ, rels = links("stories/session-expires-on-its-own.md")
        self.assertEqual(typ, "Story")
        self.assertIn(("child_of", "/epics/establish-a-session.md"), rels)
        self.assertIn(("implements", "/features/user-authentication.md"), rels)

        typ, rels = links("scenarios/session-reaches-its-limit.md")
        self.assertEqual(typ, "Scenario")
        self.assertIn(("illustrates", "/journey-stages/establish-a-session.md"), rels)
        self.assertIn(("realized_by", "/user-stories/session-expires-on-its-own.md"), rels)

        errors, _ = validate_bundle(self.tmp)
        self.assertEqual(errors, [], errors)

        seed = resolve_concept(self.tmp, "features/user-authentication.md")
        packed = pack(self.tmp, seed, hops=2, max_nodes=20)
        types = {node["type"] for node in packed["nodes"]}
        for expected in ("Feature", "JourneyStage", "UserJourney", "Persona", "Scenario", "UserStory", "Epic", "Story"):
            self.assertIn(expected, types, types)

    def test_sample_feature_pack_includes_the_journey(self):
        bundle = ROOT / "sample-knowledge"
        seed = resolve_concept(bundle, "features/user-authentication.md")
        packed = pack(bundle, seed, hops=2, max_nodes=60)
        types = {node["type"] for node in packed["nodes"]}
        self.assertIn("UserJourney", types)
        self.assertIn("UserStory", types)
        self.assertIn("DecisionRecord", types)


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


class TestNestedRelMap(unittest.TestCase):
    """A nested `rel:` map is a typed-link form some brains use. It used to be
    parsed and then dropped, so its edges never reached packs, the index, doctor
    or validate. Synthetic fixture only."""

    MEETING = """---
type: Meeting
title: Planning sync
rel:
  decides:
    - /decisions/use-queue.md
    - /decisions/drop-cron.md
  follows_up: /meetings/kickoff.md
links:
  - target: /features/checkout.md
    rel: discusses
---

# Planning sync
"""

    def _bundle(self) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for rel, title in [
            ("decisions/use-queue.md", "Use a queue"),
            ("decisions/drop-cron.md", "Drop cron"),
            ("meetings/kickoff.md", "Kickoff"),
            ("features/checkout.md", "Checkout"),
        ]:
            p = tmp / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"---\ntype: Concept\ntitle: {title}\n---\n\n# {title}\n", encoding="utf-8")
        (tmp / "meetings/planning.md").write_text(self.MEETING, encoding="utf-8")
        return tmp

    def test_edges_include_rel_map(self):
        from pkc_common import extract_concept_edges, frontmatter_links

        fm, body = parse_frontmatter(self.MEETING)
        edges = {(r, t) for r, t, _ in extract_concept_edges(fm, body)}
        self.assertEqual(
            edges,
            {
                ("discusses", "/features/checkout.md"),
                ("decides", "/decisions/use-queue.md"),
                ("decides", "/decisions/drop-cron.md"),
                ("follows_up", "/meetings/kickoff.md"),
            },
        )
        self.assertEqual(frontmatter_links(fm)[0]["rel"], "discusses")  # links: first

    def test_pack_walks_rel_map_edges(self):
        bundle = self._bundle()
        out = pack_bundle(bundle, bundle / "meetings/planning.md", hops=1, max_nodes=20, use_rg=False)
        text = json.dumps(out)
        for target in ("use-queue.md", "drop-cron.md", "kickoff.md", "checkout.md"):
            self.assertIn(target, text)



class TestSearchWholeWordNoTrustScoring(unittest.TestCase):
    """planning-board #406: BM25 by default, whole words, stop words dropped,
    trust and lifecycle frontmatter never scored."""

    def _bundle(self, trust: str) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "index.md").write_text("---\nokf_version: 0.1\ntitle: T\n---\n")
        (tmp / "decisions").mkdir()
        notes = {
            "d1": ("Retry budget", "Keep the retry budget at three calls."),
            "d2": ("Catalog sync", "Sync the catalog and dialog strings nightly."),
            "d3": ("Retry policy", "Retry budget, retry budget, retry with backoff."),
        }
        for slug, (title, body) in notes.items():
            (tmp / f"decisions/{slug}.md").write_text(
                f"---\ntype: DecisionRecord\ntitle: {title}\n{trust}---\n# {title}\n{body}\n"
            )
        return tmp

    def test_default_rank_is_bm25(self):
        b = self._bundle("")
        hits, engine = search(b, "what is the retry budget", limit=5)
        self.assertEqual(engine, "scan")
        self.assertEqual({h["path"] for h in hits}, {"/decisions/d1.md", "/decisions/d3.md"})

    def test_trust_and_lifecycle_frontmatter_do_not_change_results(self):
        old = self._bundle("status: accepted\nverified: false\ngenerated: true\n")
        new = self._bundle("status: stable\ngenerated:\n  by: pkc/capture\n  at: 2026-12-08T00:00:00Z\n")
        for q in ("what if the retry budget changes", "retry budget accepted"):
            a, _ = search(old, q, limit=5, rank="bm25")
            b, _ = search(new, q, limit=5, rank="bm25")
            self.assertEqual([(h["path"], h["score"]) for h in a], [(h["path"], h["score"]) for h in b], q)

    def test_whole_words_and_stop_words(self):
        b = self._bundle("verified: false\n")
        for rank in ("terms", "bm25"):
            self.assertEqual(search(b, "log", limit=5, rank=rank)[0], [], rank)
            self.assertEqual(search(b, "if the", limit=5, rank=rank)[0], [], rank)
            self.assertEqual(search(b, "verified", limit=5, rank=rank)[0], [], rank)
        hits, _ = search(b, "catalog", limit=5, rank="terms")
        self.assertEqual([h["path"] for h in hits], ["/decisions/d2.md"])


    def test_bad_or_missing_bundle_is_an_error(self):
        """#406: search never falls back to another folder (such as
        sample-knowledge) and never answers from a missing bundle."""
        import subprocess
        script = Path(__file__).resolve().parents[1] / "scripts" / "pkc_search.py"
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty, True)
        (empty / "sample-knowledge").mkdir()
        (empty / "sample-knowledge" / "index.md").write_text("---\ntitle: S\n---\n")
        for args in (["--repo", str(empty)], ["--bundle", str(empty / "nowhere")]):
            proc = subprocess.run([sys.executable, str(script), "anything", *args],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, (args, proc.stdout, proc.stderr))
            self.assertIn("bundle not found", proc.stderr)

    def test_explicit_bundle_without_root_index_is_searched(self):
        """#406 lab score: an explicit --bundle folder with no root index.md
        (older brains keep index.md only inside type folders) still searches,
        as it did on main."""
        import subprocess
        script = Path(__file__).resolve().parents[1] / "scripts" / "pkc_search.py"
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "decisions").mkdir()
        (root / "decisions" / "index.md").write_text("---\ntitle: Decisions\n---\n")
        (root / "decisions" / "jwt.md").write_text(
            "---\ntype: Decision\ntitle: Use JWT tokens\n---\nWe chose JWT tokens.\n")
        for rank in ("bm25", "terms"):
            proc = subprocess.run([sys.executable, str(script), "jwt", "--bundle", str(root),
                                   "--json", "--rank", rank, "--engine", "scan"],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, (rank, proc.stderr))
            self.assertIn("/decisions/jwt.md", proc.stdout, rank)


class TestCoordination(unittest.TestCase):
    """#406 lab score (L2d): the bm25 rank prefers a page that holds every
    query word over one that holds a single rare word."""

    def test_page_with_all_words_first(self):
        import pkc_rank
        notes = {
            "/decisions/all.md": {"fm": {"type": "Decision", "title": "Payroll vendor"},
                                  "body": "We picked the payroll vendor after the audit.", "links": []},
            "/meetings/rare.md": {"fm": {"type": "Meeting", "title": "Standup"},
                                  "body": "Zephyrine mentioned once.", "links": []},
        }
        for i in range(8):  # payroll and vendor are common (5 of 10 pages), zephyrine rare (1 of 10)
            body = "payroll vendor audit" if i < 4 else "unrelated weekly notes"
            notes[f"/notes/n{i}.md"] = {"fm": {"type": "Note", "title": f"Note {i}"}, "body": body, "links": []}
        got = [p for p, _ in pkc_rank.rank(notes, "payroll vendor zephyrine decision", keys_weight=0)]
        self.assertNotEqual(got[0], "/meetings/rare.md", got)

    def test_single_word_query_unchanged(self):
        import pkc_rank
        notes = {"/a.md": {"fm": {"title": "A"}, "body": "ledger", "links": []},
                 "/b.md": {"fm": {"title": "B"}, "body": "other", "links": []}}
        self.assertEqual([p for p, _ in pkc_rank.rank(notes, "ledger")], ["/a.md"])


class TestReferenceTokens(unittest.TestCase):
    """#406 IF-reference probe: a ticket reference (IF-123) is one token matched
    whole in both ranks; its letter part is not dropped as the stop word "if"."""

    PAGES = {
        "if-ref": ("Payment retry rollout for IF-123", "IF-123 raises the payment gateway retry timeout from 5 to 15 seconds."),
        "if-word": ("Gateway fallback rule", "Retry the payment gateway call if it times out, and stop if it fails three times."),
        "if-substr": ("Notify verified users of config diff", "Notify verified users when the configuration diff is ready. Specify the identifier."),
        "if-near-id": ("Refund export IF-1234", "IF-1234 adds a nightly refund export. It does not touch payment retries."),
        "other-ref": ("Docs fix PR-123", "PR-123 fixes a typo in the README."),
        "if-split": ("Batch row check", "Reject the batch if 123 rows or more fail validation."),
    }

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.b = self.tmp / "knowledge"
        (self.b).mkdir()
        (self.b / "index.md").write_text("---\ntype: Index\ntitle: Index\n---\n", encoding="utf-8")
        for pid, (title, body) in self.PAGES.items():
            f = self.b / "decisions" / f"{pid}.md"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"---\ntype: Decision\ntitle: {title}\ndescription: {title}\n"
                         f"verified:\n  by: human:test\n  at: 2026-12-08T00:00:00Z\n---\n\n{body}\n", encoding="utf-8")

    def ids(self, q, rank):
        hits, _ = search(self.b, q, limit=8, rank=rank, use_rg=False, use_index=False)
        return [Path(h["path"]).stem for h in hits]

    def test_reference_found_first_and_matched_whole(self):
        for rank in ("bm25", "terms"):
            qs = ["IF-123", "IF-123 payment retry timeout"]
            if rank == "bm25":  # terms is AND-matched, so "change" must appear too
                qs.append("What does IF-123 change?")
            for q in qs:
                got = self.ids(q, rank)
                self.assertTrue(got and got[0] == "if-ref", (rank, q, got))
            got = self.ids("IF-123", rank)
            for bad in ("if-near-id", "other-ref", "if-split", "if-word", "if-substr"):
                self.assertNotIn(bad, got, rank)

    def test_plain_if_and_absent_reference_return_nothing(self):
        for rank in ("bm25", "terms"):
            self.assertEqual(self.ids("if", rank), [], rank)
            self.assertEqual(self.ids("IF-999", rank), [], rank)
        self.assertEqual(self.ids("what happens if the gateway times out", "bm25"),
                         self.ids("what happens the gateway times out", "bm25"))
class TestStemmingAndWholeWords(unittest.TestCase):
    """Porter2 stemming on index and query, whole words only, keyword field
    extraction on word boundaries."""

    FROZEN = {
        "meeting": "meet", "meetings": "meet", "decided": "decid", "decides": "decid",
        "tables": "tabl", "classes": "class", "processes": "process", "created": "creat",
        "queries": "queri", "sources": "sourc", "used": "use", "running": "run",
        "statuses": "status", "scheduled": "schedul", "notify": "notifi", "diff": "diff",
    }
    PAIRS = [("table", "tables"), ("pipeline", "pipelines"), ("class", "classes"),
             ("process", "processes"), ("create", "created"), ("query", "queries"),
             ("source", "sources"), ("decide", "decided"), ("meeting", "meetings"),
             ("use", "used"), ("run", "running"), ("status", "statuses"), ("schedule", "scheduled")]

    def test_frozen_porter2_stems(self):
        import okf_stem
        for word, want in self.FROZEN.items():
            self.assertEqual(okf_stem.stem(word), want, word)

    def test_inflections_share_one_token(self):
        import pkc_rank
        for a, b in self.PAIRS:
            self.assertEqual(pkc_rank.tokenize(a), pkc_rank.tokenize(b), (a, b))
        self.assertEqual(pkc_rank.tokenize("if it is a"), [])

    def test_meeting_kinds_are_whole_words(self):
        import pkc_rank
        keys = pkc_rank.keyword_text(
            {"title": "Recall async preview", "description": "demonstrate the callback"}, "", [], {})
        for bad in ("call", "sync", "review", "demo"):
            self.assertNotIn(bad, keys.split(), keys)
        keys = pkc_rank.keyword_text({"title": "Weekly sync and design reviews"}, "", [], {})
        self.assertIn("sync", keys.split())
        self.assertIn("reviews", keys.split())

    def _bundle(self) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "index.md").write_text("---\nokf_version: 0.1\ntitle: T\n---\n")
        (tmp / "decisions").mkdir()
        notes = {
            "d1": ("Notifier", "We notify owners and diff the tables nightly."),
            "d2": ("Gate", "Run the gate if the pipeline was created."),
        }
        for slug, (title, body) in notes.items():
            (tmp / f"decisions/{slug}.md").write_text(
                f"---\ntype: DecisionRecord\ntitle: {title}\n---\n# {title}\n{body}\n")
        return tmp

    def test_if_never_matches_notify_or_diff(self):
        b = self._bundle()
        for rank in ("terms", "bm25"):
            for q in ("if", "ie", "tif"):
                self.assertEqual(search_bundle(b, q, limit=5, rank=rank)[0], [], (rank, q))

    def test_search_matches_inflected_forms(self):
        b = self._bundle()
        hits, _ = search_bundle(b, "table", limit=5, rank="bm25")
        self.assertEqual([h["path"] for h in hits], ["/decisions/d1.md"])
        hits, _ = search_bundle(b, "pipelines creation", limit=5, rank="bm25")
        self.assertEqual([h["path"] for h in hits][:1], ["/decisions/d2.md"])


if __name__ == "__main__":
    sys.exit(main())
