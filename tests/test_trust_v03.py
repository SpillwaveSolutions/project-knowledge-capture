#!/usr/bin/env python3
"""OKF v0.3 trust shapes in PKC's single write path (planning-board #365). Synthetic data only."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pkc_common as c  # noqa: E402


class TrustShapes(unittest.TestCase):
    def setUp(self):
        self.bundle = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.bundle)

    def write(self, **fm):
        base = {"type": "Discovery", "title": "T", "timestamp": "2026-01-01T00:00:00Z"}
        base.update(fm)
        path, action = c.write_concept(self.bundle, "/discoveries/t.md", base, "# T\n")
        meta, _ = c.parse_frontmatter(path.read_text(encoding="utf-8"))
        return meta, action

    def test_booleans_become_v03_shapes(self):
        meta, _ = self.write(verified=False, generated=True)
        self.assertEqual(meta["generated"], {"by": c.PKC_ACTOR, "at": "2026-01-01T00:00:00Z"})
        self.assertNotIn("verified", meta)
        self.assertEqual(c.trust_tier(meta), "unverified")

    def test_verified_true_is_a_machine_event_never_human(self):
        meta, _ = self.write(verified=True, author="human:someone")
        self.assertEqual(meta["verified"], [{"by": c.PKC_ACTOR, "at": "2026-01-01T00:00:00Z"}])
        self.assertEqual(meta["generated"]["by"], "human:someone")
        self.assertEqual(c.trust_tier(meta), "machine-confirmed")

    def test_rewrite_is_idempotent_and_keeps_reviews(self):
        first, _ = self.write(verified=True)
        again, action = self.write(verified=True)
        self.assertEqual(action, "skipped")
        self.assertEqual(again["verified"], first["verified"])
        kept, _ = self.write(verified=False, stable_timestamp=True)
        self.assertEqual(kept["verified"], first["verified"])  # a recapture never drops a review
        self.assertEqual(c.trust_tier(kept), "machine-confirmed")

    def test_new_content_time_makes_old_reviews_stale(self):
        self.write(verified=True)
        meta, _ = self.write(timestamp="2026-02-01T00:00:00Z")
        self.assertEqual(c.trust_tier(meta), "unverified")

    def test_human_review_and_migrated_shape(self):
        meta = {"generated": {"by": "a/b", "at": "2026-01-01T00:00:00Z"},
                "verified": [{"by": "human:x", "at": "2026-01-02T00:00:00Z"}]}
        self.assertEqual(c.trust_tier(meta), "human-reviewed")
        self.assertEqual(c.concept_time(meta), "2026-01-01T00:00:00Z")  # no timestamp after migration
        self.assertTrue(c.is_verified({"verified": True}))  # unmigrated boolean still reads


if __name__ == "__main__":
    unittest.main()
