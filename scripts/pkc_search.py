#!/usr/bin/env python3
"""Full-text search over a PKC knowledge bundle (Git stays source of truth).

Ladder: SQLite index → ripgrep prefilter → linear scan. Ranking is always
computed in Python over the candidate files, so scores stay identical to a
full scan. `--no-index` / `--no-rg` force a lower rung.

Usage:
  python3 scripts/pkc_search.py "JWT refresh" --bundle sample-knowledge
  python3 scripts/pkc_search.py JWT --type DecisionRecord,Feature --json
  python3 scripts/pkc_search.py JWT --rg
  python3 scripts/pkc_search.py JWT --no-rg --no-index
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pkc_common import (  # noqa: E402
    find_rg,
    frontmatter_links,
    is_concept_rel,
    iter_concepts,
    parse_frontmatter,
    resolve_knowledge_root,
    rg_list_files,
)
from pkc_index import open_graph  # noqa: E402
import pkc_rank  # noqa: E402


def tokenize(q: str) -> list[str]:
    """Whole-word query terms for ``--rank terms``: word tokens, stop words dropped.

    Terms are matched as whole words (``_count``), never as substrings, so "if"
    does not match "verified" and "log" does not match "catalog"."""
    out = []
    for t in re.findall(r"[a-z0-9][a-z0-9_.-]*[a-z0-9]|[a-z0-9]", q.lower()):
        if t not in pkc_rank.STOP:
            out.append(t)
    return list(dict.fromkeys(out))


def _count(hay: str, term: str) -> int:
    """Whole-word occurrences of ``term`` in ``hay`` (both lowercase)."""
    return len(re.findall(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", hay))


def _prefix_ok(rel: str, prefix: str) -> bool:
    if not prefix:
        return True
    return rel.lstrip("/").startswith(prefix.lstrip("/"))


def _scan_candidates(bundle: Path, prefix: str) -> list[Path]:
    universe = iter_concepts(bundle)
    if not prefix:
        return universe
    return [p for p in universe if _prefix_ok(p.relative_to(bundle).as_posix(), prefix)]


def _filter_rg_hits(bundle: Path, hits: list[Path], prefix: str) -> list[Path]:
    """String-only filter. Resolves the bundle root once, never the universe."""
    bundle_root = bundle.resolve()
    out: list[Path] = []
    for p in hits:
        try:
            rel = p.relative_to(bundle_root).as_posix()
        except ValueError:
            continue
        if not _prefix_ok(rel, prefix):
            continue
        if not is_concept_rel(rel):
            continue
        out.append(p)
    return out


def candidate_files(
    bundle: Path,
    terms: list[str],
    *,
    path_prefix: str | None = None,
    use_rg: bool | None = None,
    use_index: bool | None = None,
    index_engine: str = "index",
) -> tuple[list[Path], str]:
    """Return (files, engine) where engine is 'index', 'rg', or 'scan'."""
    prefix = (path_prefix or "").lstrip("/")

    if use_index is not False:
        graph = open_graph(bundle)
        if graph is not None:
            try:
                # Index hits are already valid concept rel-paths (the indexer
                # only ingests iter_concepts output). Prefix-check as strings;
                # do not materialize the universe or Path.resolve() per file.
                hits = graph.candidates(terms, engine=index_engine)
                files = []
                for p in hits:
                    try:
                        rel = p.relative_to(bundle).as_posix()
                    except ValueError:
                        continue
                    if _prefix_ok(rel, prefix):
                        files.append(p)
                return files, "index"
            finally:
                graph.close()
        if use_index is True:
            # Forced but unavailable — fall through rather than fail.
            pass

    if use_rg is False:
        return _scan_candidates(bundle, prefix), "scan"
    if use_rg is None and not find_rg():
        return _scan_candidates(bundle, prefix), "scan"
    hits = rg_list_files(bundle, terms, ignore_case=True, fixed_string=False)
    if hits is None:
        return _scan_candidates(bundle, prefix), "scan"
    return _filter_rg_hits(bundle, hits, prefix), "rg"


def search(
    bundle: Path,
    query: str,
    *,
    types: list[str] | None = None,
    limit: int = 20,
    path_prefix: str | None = None,
    use_rg: bool | None = None,
    use_index: bool | None = None,
    index_engine: str = "index",
    rank: str = "bm25",
    keys_weight: float = pkc_rank.DEFAULT_KEYS_WEIGHT,
    exclude: set[str] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    if rank == "bm25":
        return _search_bm25(
            bundle, query, types=types, limit=limit, path_prefix=path_prefix,
            keys_weight=keys_weight, exclude=exclude or set(),
        ), "scan"
    terms = tokenize(query)
    if not terms:
        return [], "scan"

    # rg yields resolved paths, so on a symlinked root the rel path built for
    # each hit below raised ValueError against the caller's bundle (#85).
    # /var -> /private/var on macOS, a symlinked checkout, a bind mount. Every
    # engine derives its paths from the bundle it is handed, so resolving once
    # here makes candidate_files and the loop below agree. One syscall, not one
    # per file: _filter_rg_hits keeps its own guard for direct callers.
    bundle = bundle.resolve()
    type_filter = {t.lower() for t in (types or []) if t}
    results: list[dict[str, Any]] = []
    files, engine = candidate_files(
        bundle,
        terms,
        path_prefix=path_prefix,
        use_rg=use_rg,
        use_index=use_index,
        index_engine=index_engine,
    )

    for path in files:
        rel = "/" + path.relative_to(bundle).as_posix()
        text = path.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(text)
        ctype = str(fm.get("type") or "Unknown")
        if type_filter and ctype.lower() not in type_filter:
            continue

        # Filenames are not content: the stem never enters the haystack, so
        # scan, rg, and the index agree on every hit. Display still falls
        # back to the stem below.
        hay_title = str(fm.get("title") or "").lower()
        hay_desc = str(fm.get("description") or "").lower()
        hay_tags = " ".join(str(t) for t in (fm.get("tags") or [])).lower()
        hay_body = body.lower()
        full = f"{hay_title}\n{hay_desc}\n{hay_tags}\n{hay_body}"

        score = 0
        hits: list[str] = []
        missing = False
        for term in terms:
            if not _count(full, term):
                missing = True
                break
            # AND semantics, whole words
            c_title = _count(hay_title, term)
            c_desc = _count(hay_desc, term)
            c_tags = _count(hay_tags, term)
            c_body = _count(hay_body, term)
            score += c_title * 10 + c_desc * 5 + c_tags * 4 + min(c_body, 8)
            if c_title:
                hits.append("title")
            if c_desc:
                hits.append("description")
            if c_tags:
                hits.append("tags")
            if c_body:
                hits.append("body")
        if missing or score <= 0:
            continue
        if exclude and rel in exclude:
            continue

        snippet = _snippet(body or hay_desc, terms)
        results.append(
            {
                "path": rel,
                "type": ctype,
                "title": pkc_rank.as_text(fm.get("title")) or path.stem,
                "description": pkc_rank.as_text(fm.get("description")),
                "status": fm.get("status"),
                "score": score,
                "hits": sorted(set(hits)),
                "snippet": snippet,
            }
        )

    results.sort(key=lambda r: (-r["score"], r["title"]))
    return results[:limit], engine


def _search_bm25(
    bundle: Path,
    query: str,
    *,
    types: list[str] | None,
    limit: int,
    path_prefix: str | None,
    keys_weight: float,
    exclude: set[str],
) -> list[dict[str, Any]]:
    """OR-semantics BM25 over every concept, plus the keyword field (pkc_rank).

    Every note is read because BM25 needs corpus statistics and a question
    rarely repeats all the words of the note that answers it, so the rg/index
    AND prefilter would drop the right note. Statistics cover the whole bundle;
    type, prefix and exclude filters apply to the ranked list.
    """
    bundle = bundle.resolve()
    type_filter = {t.lower() for t in (types or []) if t}
    notes: dict[str, dict[str, Any]] = {}
    for path in iter_concepts(bundle):
        rel = "/" + path.relative_to(bundle).as_posix()
        fm, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        notes[rel] = {"fm": fm, "body": body, "links": frontmatter_links(fm)}
    terms = tokenize(query)
    results: list[dict[str, Any]] = []
    for rel, score in pkc_rank.rank(notes, query, keys_weight=keys_weight):
        if rel in exclude or not _prefix_ok(rel, path_prefix or ""):
            continue
        fm, body = notes[rel]["fm"], notes[rel]["body"]
        ctype = str(fm.get("type") or "Unknown")
        if type_filter and ctype.lower() not in type_filter:
            continue
        results.append(
            {
                "path": rel,
                "type": ctype,
                "title": pkc_rank.as_text(fm.get("title")) or Path(rel).stem,
                "description": pkc_rank.as_text(fm.get("description")),
                "status": fm.get("status"),
                "score": round(score, 4),
                "hits": [],
                "snippet": _snippet(body or pkc_rank.as_text(fm.get("description")), terms),
            }
        )
        if len(results) >= limit:
            break
    return results


def _snippet(body: str, terms: list[str], width: int = 160) -> str:
    low = body.lower()
    pos = -1
    for t in terms:
        i = low.find(t)
        if i >= 0:
            pos = i
            break
    if pos < 0:
        text = re.sub(r"\s+", " ", body).strip()
        return text[:width] + ("…" if len(text) > width else "")
    start = max(0, pos - 40)
    end = min(len(body), pos + width)
    frag = re.sub(r"\s+", " ", body[start:end]).strip()
    if start > 0:
        frag = "…" + frag
    if end < len(body):
        frag = frag + "…"
    return frag


def render(results: list[dict[str, Any]], query: str) -> str:
    lines = [f"# Search: {query}", "", f"{len(results)} hit(s)", ""]
    if not results:
        lines.append("_No matches._")
        return "\n".join(lines) + "\n"
    for r in results:
        lines.append(f"## [{r['title']}]({r['path']}) · `{r['type']}` · score {r['score']}")
        if r.get("description"):
            lines.append("")
            lines.append(r["description"])
        if r.get("snippet"):
            lines.append("")
            lines.append(f"> {r['snippet']}")
        if r.get("hits"):
            lines.append("")
            lines.append(f"_hits: {', '.join(r['hits'])}_")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PKC full-text search")
    parser.add_argument("query", help="Search question or terms")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--bundle", default=None)
    parser.add_argument("--type", dest="types", default=None, help="Comma-separated types")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--prefix", default=None, help="Path prefix filter e.g. decisions/")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--rg",
        action="store_true",
        help="Use ripgrep to prefilter candidate files (default when rg is on PATH)",
    )
    parser.add_argument(
        "--no-rg",
        action="store_true",
        help="Disable ripgrep; fall through to a full scan (unless the index is used)",
    )
    parser.add_argument(
        "--no-index",
        action="store_true",
        help="Disable the SQLite index; fall through to rg then scan",
    )
    parser.add_argument(
        "--engine",
        choices=("auto", "index", "fts", "rg", "scan"),
        default="auto",
        help="Force a retrieval rung. 'fts' uses FTS5 MATCH (not score-identical).",
    )
    parser.add_argument(
        "--rank",
        choices=("terms", "bm25"),
        default="bm25",
        help="bm25 (default): OR-semantics BM25 over every note with whole-bundle "
        "statistics, plus the schema-derived keyword field. terms: legacy AND-matched "
        "whole-word term counts over rg/index candidates.",
    )
    parser.add_argument(
        "--keys-weight",
        type=float,
        default=pkc_rank.DEFAULT_KEYS_WEIGHT,
        help="--rank bm25: weight of the keyword field (0 turns it off). Default 0.25.",
    )
    parser.add_argument(
        "--exclude",
        default="",
        help="Comma-separated bundle paths to leave out (e.g. notes already read)",
    )
    args = parser.parse_args(argv)

    bundle = resolve_knowledge_root(Path(args.repo).resolve(), args.bundle, strict=True)
    # An explicit --bundle that is a folder is searched as given (as before
    # #406: older brains may have no root index.md). Only the implicit root
    # must be an initialized bundle, so search never answers from a folder
    # the user did not name.
    if args.bundle:
        found = bundle.is_dir()
    else:
        found = bundle.is_dir() and (bundle / "index.md").is_file()
    if not found:
        hint = "" if args.bundle else " (no index.md). Pass --bundle"
        print(f"error: bundle not found: {bundle}{hint}; "
              "search never falls back to another folder.", file=sys.stderr)
        return 1

    if args.rg and args.no_rg:
        print("error: --rg and --no-rg are mutually exclusive", file=sys.stderr)
        return 2

    use_index: bool | None = None
    use_rg: bool | None = None
    index_engine = "index"
    if args.engine == "scan":
        use_index = False
        use_rg = False
    elif args.engine == "rg":
        use_index = False
        use_rg = True
    elif args.engine == "index":
        use_index = True
        use_rg = False
    elif args.engine == "fts":
        use_index = True
        use_rg = False
        index_engine = "fts"
    else:
        if args.no_index:
            use_index = False
        if args.no_rg:
            use_rg = False
        elif args.rg:
            use_rg = True
            if not find_rg():
                print(
                    "pkc_search: rg not found; falling back. "
                    "Install ripgrep or pass --no-rg. See /pkc-setup.",
                    file=sys.stderr,
                )

    types = [t.strip() for t in (args.types or "").split(",") if t.strip()] or None
    results, engine = search(
        bundle,
        args.query,
        types=types,
        limit=args.limit,
        path_prefix=args.prefix,
        use_rg=use_rg,
        use_index=use_index,
        index_engine=index_engine,
        rank=args.rank,
        keys_weight=args.keys_weight,
        exclude={("/" + e.strip().lstrip("/")) for e in args.exclude.split(",") if e.strip()},
    )

    if args.json:
        import json

        print(
            json.dumps(
                {
                    "query": args.query,
                    "count": len(results),
                    "engine": engine,
                    "results": results,
                },
                indent=2,
            )
        )
    else:
        print(render(results, args.query))
    return 0


if __name__ == "__main__":
    sys.exit(main())
