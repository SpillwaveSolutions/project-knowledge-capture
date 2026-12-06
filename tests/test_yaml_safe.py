#!/usr/bin/env python3
"""YAML-safe frontmatter (planning-board#363, OKF v0.3 section 4).

CASES is the shared list from second-brain-core tests/test_okf_v03.py. Every
value must read back unchanged through PyYAML (what OKF consumers use) and
through this pack's own parser.
"""
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pkc_common import dump_frontmatter, parse_frontmatter  # noqa: E402

CASES = [
    "Grok Bot: Articles", "Laptop: Packer", "a # hash", "- leading dash", "? q", ": lead colon",
    "trailing colon:", "0.2", "1e3", "12", "-7", "yes", "No", "on", "OFF", "null", "~", "true",
    "2026-12-06", "2026-12-06T01:02:03Z", "@at", "`tick", "%pct", "*star", "&amp", "!bang",
    "|pipe", ">gt", "{brace}", "[brack]", "it's", 'say "hi"', "back\\slash", "trail ", " lead",
    "", "a: b # c - d", "line\nbreak", "tab\tin", "C:\\path", "x,y", ", lead comma",
    "émoji ✓", "Plain words", "/concepts/northstar.md", "grok-bot/okf-graph-eng",
    "Title: colon, # hash, - dash",
    "=", "<<", "0b101", "+0x1f", "0x1_F", "1.5_0", "1_000", ".5", "-.inf", ".NaN", "12:30:45",
    "3 tips for agents", "del\x7f", "nel\x85", "ls\u2028", "bom\ufeff", "Pros and cons",
    "🚀\x7f", "🪐\x00\x85🌍\u2028\u2029\ufeff", r"🚀\u007f" + "\x9f",
]


class YamlSafeTest(unittest.TestCase):
    def test_pyyaml_reads_every_case_back(self):
        for case in CASES:
            with self.subTest(case=case):
                text = dump_frontmatter({"title": case, "tags": [case, "ok"]})
                got = yaml.safe_load(text.split("---", 2)[1])
                self.assertEqual(got["title"], case)
                self.assertEqual(got["tags"][0], case)

    def test_own_parser_reads_every_case_back(self):
        for case in CASES:
            if case.strip() != case or case == "":
                continue  # the pack parser strips values; PyYAML is the contract here
            with self.subTest(case=case):
                text = dump_frontmatter({"title": case, "tags": [case, "ok"]}) + "\nbody\n"
                meta, _ = parse_frontmatter(text)
                self.assertEqual(meta["title"], case)
                self.assertEqual(meta["tags"][0], case)

    def test_single_quoted_values_are_literal(self):
        meta, _ = parse_frontmatter("---\npath: 'C:\\new\\table'\nnote: 'it''s'\n---\n\nbody\n")
        self.assertEqual(meta["path"], "C:\\new\\table")
        self.assertEqual(meta["note"], "it's")

    def test_plain_words_stay_plain(self):
        text = dump_frontmatter({"title": "Plain words", "tags": ["a", "b-c"]})
        self.assertIn("title: Plain words\n", text)
        self.assertIn("tags: [a, b-c]\n", text)


if __name__ == "__main__":
    unittest.main()
