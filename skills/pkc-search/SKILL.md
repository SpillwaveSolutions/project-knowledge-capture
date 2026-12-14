---
name: pkc-search
description: Full-text search over the knowledge bundle (BM25 over whole words, type filters). Use when finding decisions, meetings, or features by keyword.
---

# PKC Search

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pkc_search.py" "JWT refresh" --repo .
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pkc_search.py" JWT --type DecisionRecord,Feature --json
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pkc_search.py" JWT --rank terms --engine index
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pkc_search.py" JWT --rank terms --no-index --rg
```

Default `--rank bm25`: OR-semantics BM25 over every note (whole-bundle
statistics), whole word tokens, English stop words dropped, plus the
schema-derived keyword field. Only title, description, tags and content
fields (date, attendees, owner...) are scored from frontmatter; trust and
lifecycle keys (status, verified, generated) never are.

`--rank terms` is the legacy AND match: whole words, stop words dropped,
title > description > tags > body. Its ladder is SQLite index → ripgrep →
full scan. Ranking stays in Python, so
`--engine scan` and the index path return the same scores. `--engine fts`
uses FTS5 MATCH (prefix tokens; not score-identical). Missing index or rg
is not an error. See `/pkc-index` and `/pkc-setup`.

After hits, the parent should spawn `/pkc-retrieve` rather than packing
inline. Offer `/pkc-context --tiny` only when a deterministic pack is the
goal (verification, mermaid), not Q&A retrieval.
