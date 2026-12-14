#!/usr/bin/env python3
"""Shared helpers for Project Knowledge Capture (PKC)."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import contextlib
import hashlib
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CATALOGS = (
    "meetings",
    "experiments",
    "discoveries",
    "decisions",
    "assumptions",
    "questions",
    "features",
    "requirements",
    "specs",
    "designs",
    "releases",
    "code",
    "packages",
    "tickets",
    "epics",
    "stories",
    "tasks",
    "subtasks",
    "bugs",
    "branches",
    "projects",
    "risks",
    "acceptance",
    "write-events",
    "personas",
    "journeys",
    "journey-stages",
    "scenarios",
    "user-stories",
)

TYPE_TO_DIR = {
    "Meeting": "meetings",
    "Experiment": "experiments",
    "Discovery": "discoveries",
    "DecisionRecord": "decisions",
    "Assumption": "assumptions",
    "Question": "questions",
    "Feature": "features",
    "Requirement": "requirements",
    "Specification": "specs",
    "Design": "designs",
    "Release": "releases",
    "CodeChange": "code",
    "Package": "packages",
    "Module": "packages",
    "Risk": "risks",
    "Acceptance": "acceptance",
    "TicketLink": "tickets",
    "Epic": "epics",
    "Story": "stories",
    "Task": "tasks",
    "Subtask": "subtasks",
    "Bug": "bugs",
    "Branch": "branches",
    "ContextPack": "packs",
    "Project": "projects",
    "WriteEvent": "write-events",
    "Persona": "personas",
    "UserJourney": "journeys",
    "JourneyStage": "journey-stages",
    "Scenario": "scenarios",
    "UserStory": "user-stories",
}

DEFAULT_RELATIONS = (
    "depends_on",
    "routes_to",
    "implements",
    "documents",
    "uses",
    "owns",
    "supersedes",
    "related_to",
    "tracks",
    "maps_to",
    "satisfies",
    "designed_by",
    "decides",
    "informs",
    "discovered_in",
    "originates_from",
    "lands_in",
    "released_in",
    "verified_by",
    "assumes",
    "blocks",
    "answers",
    "validates",
    "invalidates",
    "mitigates",
    "exposes",
    "child_of",
    "parent_of",
    "on_branch",
    "heads",
    "affects",
    "reproduces_in",
    "fixed_in",
    "for_persona",
    "stage_of",
    "covers",
    "realized_by",
    "derived_from",
    "implements_step",
    "traces_to",
    "has_scenario",
    "golden_thread_for",
    "illustrates",
)

SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?i)\b(sk|pk|api[_-]?key|token|secret|password|passwd|pwd)[-_]?[a-z0-9]*\s*[:=]\s*['\"]?[^\s'\"\n]{8,}"
        ),
        "[REDACTED_SECRET]",
    ),
    # OpenAI-style / generic sk- keys
    (re.compile(r"\bsk-[A-Za-z0-9_-]{10,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgho_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"), "[REDACTED_GOOGLE_KEY]"),
    (
        re.compile(
            r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*\b"), "Bearer [REDACTED_TOKEN]"),
]

PII_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (
        re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}\b"),
        "[REDACTED_PHONE]",
    ),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# OKF v0.3 trust shapes (planning-board #365) ---------------------------------
#
# section 5.2: ``generated: {by, at}`` and ``verified: [{by, at}]``.
# section 5.3: only verified events at or after generated.at count; a
# ``human:`` actor means human-reviewed, any other actor machine-confirmed.
# Capture scripts still pass booleans; write_concept converts them here, so
# the single write path owns the shape. PKC never invents a ``human:`` event:
# a script's ``verified: True`` is recorded as a machine event by PKC_ACTOR.

PKC_ACTOR = "pkc/capture"
TIERS = ("human-reviewed", "machine-confirmed", "unverified")
_ACTOR_RE = re.compile(r"^([^\s/:]+/\S+|[A-Za-z][A-Za-z0-9+.-]*:\S+)$")


def _moment(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def trust_tier(fm: dict[str, Any]) -> str:
    """OKF v0.3 section 5.3 tier. A legacy boolean ``verified: true`` counts as machine-confirmed."""
    events = fm.get("verified")
    if events is True or events == "true":
        return "machine-confirmed"
    gen = fm.get("generated")
    gen_at = _moment(gen.get("at")) if isinstance(gen, dict) else None
    current = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict) or not event.get("by"):
            continue
        at = _moment(event.get("at"))
        if gen_at is None or (at is not None and at >= gen_at):
            current.append(str(event["by"]))
    if any(by.startswith("human:") for by in current):
        return "human-reviewed"
    return "machine-confirmed" if current else "unverified"


def concept_time(fm: dict[str, Any]) -> Any:
    """When the content was written: ``timestamp``, a legacy ``date``, or ``generated.at``.

    A bundle migrated by the one-pass OKF v0.3 migration has no
    ``timestamp``; its time lives in ``generated.at``.
    """
    gen = fm.get("generated")
    return fm.get("timestamp") or fm.get("date") or (gen.get("at") if isinstance(gen, dict) else None)


def is_verified(fm: dict[str, Any]) -> bool:
    return trust_tier(fm) != "unverified"


def to_v03_trust(fm: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert boolean ``generated``/``verified`` to OKF v0.3 shapes at write time.

    ``generated.at`` is the concept's ``timestamp``, so ``stable_timestamp``
    keeps it stable and a recorded review stays current. Earlier verified
    events are kept. ``author`` names the generator when it is an actor ID.
    """
    out = dict(fm)
    stamp = out.get("timestamp")
    author = out.get("author")
    by = author if isinstance(author, str) and _ACTOR_RE.match(author) else PKC_ACTOR
    gen = out.get("generated")
    if not isinstance(gen, dict) and stamp:
        out["generated"] = {"by": by, "at": str(stamp)}
    elif isinstance(gen, dict) and stamp and gen.get("at") != str(stamp):
        out["generated"] = {**gen, "at": str(stamp)}
    old_events = (previous or {}).get("verified")
    events = list(old_events) if isinstance(old_events, list) else []
    flag = out.get("verified")
    if isinstance(flag, list):
        events = [e for e in flag if isinstance(e, dict)]
    elif flag is True or flag == "true":
        at = str(stamp) if stamp else utc_now()
        if not any(isinstance(e, dict) and e.get("by") == PKC_ACTOR and e.get("at") == at for e in events):
            events.append({"by": PKC_ACTOR, "at": at})
    if events:
        out["verified"] = events
    else:
        out.pop("verified", None)
    return out


def slugify(text: str, max_len: int = 80) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[-\s]+", "-", text).strip("-")
    if not text:
        text = "untitled"
    return text[:max_len].rstrip("-")


def scrub_text(text: str, *, pii: bool = True, secrets: bool = True) -> tuple[str, list[str]]:
    found: list[str] = []
    out = text
    if secrets:
        for pat, repl in SECRET_PATTERNS:
            if pat.search(out):
                found.append(repl)
            out = pat.sub(repl, out)
    if pii:
        for pat, repl in PII_PATTERNS:
            if pat.search(out):
                found.append(repl)
            out = pat.sub(repl, out)
    seen: set[str] = set()
    labels = []
    for f in found:
        if f not in seen:
            seen.add(f)
            labels.append(f)
    return out, labels


def load_config(repo_root: Path) -> dict[str, Any]:
    candidates = [
        repo_root / ".pkc" / "config.yml",
        repo_root / ".pkc" / "config.yaml",
        repo_root / ".work" / "config.yml",
        repo_root / ".work" / "config.yaml",
    ]
    for path in candidates:
        if path.is_file():
            return _parse_simple_yaml(path.read_text(encoding="utf-8")).get("pkc", {}) or {}
    return {}


def resolve_knowledge_root(repo_root: Path, override: str | None = None, *, strict: bool = False) -> Path:
    """The bundle to use. ``strict`` (search, #406): never fall through to
    another folder such as ``sample-knowledge/``; return the intended root so
    the caller's "bundle not found" check fires."""
    if override:
        root = Path(override)
        return root if root.is_absolute() else (repo_root / root)
    cfg = load_config(repo_root)
    name = cfg.get("knowledge_root") or "knowledge"
    intended = repo_root / name
    if strict:
        return intended
    for candidate in (intended, repo_root / "sample-knowledge", repo_root / ".okf"):
        if candidate.is_dir() and (candidate / "index.md").is_file():
            if candidate != intended:
                print(
                    f"pkc: '{intended}' is not an initialized bundle; "
                    f"using '{candidate}' instead. Pass --bundle to be explicit.",
                    file=sys.stderr,
                )
            return candidate
    return intended


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if line.startswith("- "):
            item_body = line[2:].strip()
            if isinstance(parent, dict) and len(stack) >= 2 and isinstance(stack[-2][1], dict):
                gp = stack[-2][1]
                for k, v in list(gp.items()):
                    if v is parent and isinstance(v, dict) and len(v) == 0:
                        new_list: list[Any] = []
                        gp[k] = new_list
                        stack[-1] = (stack[-1][0], new_list)
                        parent = new_list
                        break
            if not isinstance(parent, list):
                continue
            if ":" in item_body and not _is_quoted(item_body):
                key, _, rest = item_body.partition(":")
                item_map: dict[str, Any] = {key.strip(): _scalar(rest.strip())}
                parent.append(item_map)
                stack.append((indent, item_map))
            else:
                parent.append(_scalar(item_body))
            continue
        if ":" in line:
            key, _, rest = line.partition(":")
            key = key.strip()
            rest = rest.strip()
            if rest == "" or rest in ("|", ">"):
                j = i
                next_line = None
                while j < len(lines):
                    peek = lines[j]
                    if peek.strip() and not peek.lstrip().startswith("#"):
                        next_line = peek
                        break
                    j += 1
                if next_line is not None:
                    next_indent = len(next_line) - len(next_line.lstrip(" "))
                    next_stripped = next_line.strip()
                    if next_indent > indent and next_stripped.startswith("- "):
                        new_list = []
                        if isinstance(parent, dict):
                            parent[key] = new_list
                        stack.append((indent, new_list))
                        continue
                new_map: dict[str, Any] = {}
                if isinstance(parent, dict):
                    parent[key] = new_map
                stack.append((indent, new_map))
            else:
                if isinstance(parent, dict):
                    parent[key] = _scalar(rest)
    return root


def _is_quoted(value: str) -> bool:
    return (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    )


class FrontmatterError(ValueError):
    """The file contains frontmatter that cannot be read safely."""


_SURROGATE = re.compile(r"[\ud800-\udfff]")
_FENCE = re.compile(r"^---[ \t]*\r?$", re.MULTILINE)
_SIMPLE_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}


def _unescape(s: str) -> str:
    """Reverse the escaping `_fmt_scalar` applies to a quoted scalar (JSON escapes)."""
    out: list[str] = []
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt in _SIMPLE_ESCAPES:
                out.append(_SIMPLE_ESCAPES[nxt])
                i += 2
                continue
            if nxt in ("u", "U"):
                width = 4 if nxt == "u" else 8
                digits = s[i + 2:i + 2 + width]
                if len(digits) != width or not re.fullmatch(r"[0-9a-fA-F]+", digits):
                    raise FrontmatterError(f"invalid Unicode escape: expected {width} hexadecimal digits")
                codepoint = int(digits, 16)
                if codepoint > 0x10ffff:
                    raise FrontmatterError("invalid Unicode escape: code point exceeds U+10FFFF")
                out.append(chr(codepoint))
                i += 2 + width
                continue
        out.append(s[i])
        i += 1
    value = "".join(out)
    if _SURROGATE.search(value):
        # Legacy JSON writers used UTF-16 escape pairs inside YAML strings.
        try:
            return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise FrontmatterError("unpaired Unicode surrogate; replace the invalid escape with the intended character") from exc
    return value


def _scalar(value: str) -> Any:
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_scalar(p.strip()) for p in _split_csv(inner)]
    if _is_quoted(value):
        if value[0] == "'":
            # YAML single quotes are literal: only '' is special.
            return value[1:-1].replace("''", "'")
        return _unescape(value[1:-1])
    if value.lower() in ("true", "yes"):
        return True
    if value.lower() in ("false", "no"):
        return False
    if value.lower() in ("null", "~", "none"):
        return None
    if value == "":
        return ""
    try:
        if "." in value:
            return float(value)
        return int(value)
    except ValueError:
        return value


def _split_csv(inner: str) -> list[str]:
    parts: list[str] = []
    buf = ""
    in_q = False
    qch = ""
    for ch in inner:
        if in_q:
            buf += ch
            if ch == qch:
                in_q = False
            continue
        if ch in ('"', "'"):
            in_q = True
            qch = ch
            buf += ch
            continue
        if ch == ",":
            parts.append(buf.strip())
            buf = ""
            continue
        buf += ch
    if buf.strip():
        parts.append(buf.strip())
    return parts


def parse_frontmatter(text: str, *, source: Path | None = None) -> tuple[dict[str, Any], str]:
    opening = _FENCE.match(text)
    if opening is None:
        return {}, text
    try:
        closing = _FENCE.search(text, opening.end())
        if closing is None:
            raise FrontmatterError("missing closing --- line")
        meta = _parse_simple_yaml(text[opening.end():closing.start()])
    except FrontmatterError as exc:
        if source is None:
            raise
        raise FrontmatterError(f"{source}: {exc}") from exc
    return meta, text[closing.end():].lstrip("\r\n")


MD_LINK = re.compile(r"\[([^\]]+)\]\((/[^)]+)\)")


def frontmatter_links(fm: dict[str, Any]) -> list[dict[str, str]]:
    """Typed links from frontmatter, as [{"target", "rel"}].

    Reads the canonical ``links:`` list (``- target: /x.md`` / ``rel: decides``)
    and the nested ``rel:`` map some brains use instead::

        rel:
          decides:
            - /decisions/a.md
          follows_up: /meetings/m0.md

    The map form used to be dropped silently, so those edges never reached the
    index, packs or graph walks (the retrieval lab found 597 such edges in one
    real brain). Both forms are merged; ``links:`` entries come first.
    """
    out: list[dict[str, str]] = []
    links = fm.get("links") or []
    if isinstance(links, list):
        for link in links:
            if isinstance(link, dict) and link.get("target"):
                out.append({"target": str(link["target"]), "rel": str(link.get("rel") or "related_to")})
    rel_map = fm.get("rel")
    if isinstance(rel_map, dict):
        for name, targets in rel_map.items():
            if isinstance(targets, (str, int, float)):
                targets = [targets]
            if not isinstance(targets, list):
                continue
            for tgt in targets:
                if isinstance(tgt, dict):
                    tgt = tgt.get("target")
                if isinstance(tgt, str) and tgt.strip():
                    out.append({"target": tgt.strip(), "rel": str(name)})
    return out


def extract_concept_edges(fm: dict[str, Any], body: str) -> list[tuple[str, str, str]]:
    """Typed frontmatter links plus absolute Markdown body links.

    Returns (rel, target, label). Targets are in-bundle absolute paths.
    Catalogs and packs are not filtered here — callers skip those files.
    """
    edges: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    for link in frontmatter_links(fm):
        tgt = link["target"]
        rel = link["rel"]
        if not tgt.startswith("/"):
            continue
        key = (rel, tgt)
        if key in seen:
            continue
        seen.add(key)
        edges.append((rel, tgt, Path(tgt).stem))

    for m in MD_LINK.finditer(body or ""):
        label, tgt = m.group(1), m.group(2).split("#", 1)[0]
        if not tgt.startswith("/"):
            continue
        key = ("links_to", tgt)
        if key in seen:
            continue
        if any(t == tgt for _, t, _ in edges):
            continue
        seen.add(key)
        edges.append(("links_to", tgt, label))

    return edges


def dump_frontmatter(data: dict[str, Any]) -> str:
    lines = ["---"]
    for key, value in data.items():
        lines.extend(_dump_key(key, value, 0))
    lines.append("---")
    return "\n".join(lines) + "\n"


def _dump_key(key: str, value: Any, indent: int) -> list[str]:
    pad = "  " * indent
    if isinstance(value, dict):
        out = [f"{pad}{key}:"]
        for k, v in value.items():
            out.extend(_dump_key(k, v, indent + 1))
        return out
    if isinstance(value, list):
        if not value:
            return [f"{pad}{key}: []"]
        if all(isinstance(x, (str, int, float, bool)) or x is None for x in value):
            if all(isinstance(x, str) and re.match(r"^[\w./:@+-]+$", x) and not _needs_quote(x) for x in value):
                inner = ", ".join(str(x) for x in value)
                return [f"{pad}{key}: [{inner}]"]
        out = [f"{pad}{key}:"]
        ipad = "  " * (indent + 1)
        for item in value:
            if isinstance(item, dict):
                first = True
                for k, v in item.items():
                    if first:
                        out.append(f"{ipad}- {k}: {_fmt_scalar(v)}")
                        first = False
                    else:
                        out.append(f"{ipad}  {k}: {_fmt_scalar(v)}")
            else:
                out.append(f"{ipad}- {_fmt_scalar(item)}")
        return out
    return [f"{pad}{key}: {_fmt_scalar(value)}"]


# YAML-safe quoting (planning-board#363). Same rule as second-brain-core
# scripts/okf_v03.py; the cases in tests/test_yaml_safe.py come from there.
_YAML_SPECIAL_ANYWHERE = set(":#{}[]&*!|>'\"%@`")
_YAML_SPECIAL_START = set("-?,") | _YAML_SPECIAL_ANYWHERE
_YAML_RESERVED = {"true", "false", "yes", "no", "on", "off", "null", "y", "n", "~", "none", "=", "<<"}
# Anything that starts like a number (sign or dot, then a digit) may read back
# as an int, float, date, or sexagesimal number under some YAML reader.
_YAML_NUMBER_START = re.compile(r"[-+.]?\d")
_YAML_SPECIAL_FLOAT = re.compile(r"[-+]?\.(inf|nan)", re.IGNORECASE)


def _yaml_printable(c: str) -> bool:
    return c.isprintable() and c not in "\u0085\u2028\u2029\ufeff"


def _needs_quote(s: str) -> bool:
    """True when a plain YAML scalar would not read back as the same string."""
    if s == "" or s.strip() != s:
        return True
    if s[0] in _YAML_SPECIAL_START or any(c in _YAML_SPECIAL_ANYWHERE for c in s):
        return True
    if not all(_yaml_printable(c) for c in s):
        return True
    if s.lower() in _YAML_RESERVED:
        return True
    return bool(_YAML_NUMBER_START.match(s) or _YAML_SPECIAL_FLOAT.fullmatch(s))


# JSON already escapes C0 controls. YAML also rejects or interprets these
# literal code points inside JSON strings. Keep supplementary characters intact.
_YAML_UNSAFE = re.compile(r"[\x7f-\x9f\u2028\u2029\ud800-\udfff\ufeff\ufffe\uffff]")


def _fmt_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value)
    if _needs_quote(s):
        encoded = json.dumps(s, ensure_ascii=False)
        return _YAML_UNSAFE.sub(lambda m: f"\\u{ord(m[0]):04x}", encoded)
    return s


def write_concept(
    bundle: Path,
    rel_path: str,
    frontmatter: dict[str, Any],
    body: str,
    *,
    merge: bool = True,
    create_only: bool = False,
    dry_run: bool = False,
) -> tuple[Path, str]:
    """Write a concept. Returns (path, action).

    action is one of "created", "updated", "skipped", "exists", "refused".
    With ``dry_run=True``, compute the same action without changing the filesystem.
    """
    path = bundle / rel_path.lstrip("/")
    if "timestamp" not in frontmatter:
        frontmatter = {**frontmatter, "timestamp": utc_now()}
    if path.is_file():
        if create_only:
            return path, "exists"
        existing = path.read_text(encoding="utf-8")
        if merge:
            old_fm, old_body = parse_frontmatter(existing)
            ts = old_fm.get("truth_state")
            if ts in ("snapshot", "superseded", "archived") and frontmatter.get(
                "truth_state", "current"
            ) == "current":
                if not frontmatter.get("force"):
                    return path, "refused"
            new_fm = {**old_fm, **{k: v for k, v in frontmatter.items() if k != "force"}}
            old_time = concept_time(old_fm)
            if old_time and old_fm.get("title") == new_fm.get("title"):
                if frontmatter.get("stable_timestamp"):
                    new_fm["timestamp"] = old_time
            new_fm.pop("force", None)
            new_fm.pop("stable_timestamp", None)
            new_fm = to_v03_trust(new_fm, old_fm)
            content = dump_frontmatter(new_fm) + "\n" + (body.strip() or old_body).rstrip() + "\n"
            if content == existing:
                return path, "skipped"
            if not dry_run:
                path.write_text(content, encoding="utf-8")
            return path, "updated"
        content = dump_frontmatter(to_v03_trust(frontmatter)) + "\n" + body.rstrip() + "\n"
        if content == existing:
            return path, "skipped"
        if not dry_run:
            path.write_text(content, encoding="utf-8")
        return path, "updated"
    fm = to_v03_trust({k: v for k, v in frontmatter.items() if k not in ("force", "stable_timestamp")})
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_frontmatter(fm) + "\n" + body.rstrip() + "\n", encoding="utf-8")
    return path, "created"


def _escape_link_label(label: Any) -> str:
    """Make a concept title safe to use as a Markdown link label.

    YAML titles may be typed scalars (for example integers or booleans), so
    normalize to text at the rendering boundary. Kept as one function so the
    catalog renderers cannot drift apart on escaping.
    """
    return str(label).replace("[", "\\[").replace("]", "\\]")


def _catalog_label(fm_c: dict[str, Any], path: Path) -> str:
    """Pick and escape the label for one catalog entry.

    Both renderers below call this, so the fallback rule cannot drift between
    them. `or` alone would send a falsy-but-real title (`0`, `false`) to the
    stem, so only a missing or empty title falls back.
    """
    title = fm_c.get("title")
    return _escape_link_label(path.stem if title is None or title == "" else title)


def ensure_catalog_index(bundle: Path, catalog: str, title: str | None = None) -> Path:
    cat_dir = bundle / catalog
    cat_dir.mkdir(parents=True, exist_ok=True)
    index = cat_dir / "index.md"
    if index.is_file():
        return index
    t = title or catalog.replace("-", " ").title()
    fm = {
        "type": "Catalog",
        "title": t,
        "description": f"Catalog of {t.lower()} concepts",
        "timestamp": utc_now(),
        "tags": ["catalog", catalog],
    }
    body = f"# {t}\n\nConcepts in this catalog:\n\n"
    for p in sorted(cat_dir.glob("*.md")):
        if p.name == "index.md":
            continue
        fm_c, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        label = _catalog_label(fm_c, p)
        body += f"- [{label}](/{catalog}/{p.name})\n"
    if body.endswith(":\n\n"):
        body += "_None yet._\n"
    index.write_text(dump_frontmatter(fm) + "\n" + body, encoding="utf-8")
    return index


def refresh_catalog_index(bundle: Path, catalog: str) -> None:
    if catalog not in CATALOGS:
        return
    cat_dir = bundle / catalog
    if not cat_dir.is_dir():
        return
    ensure_catalog_index(bundle, catalog)
    index = cat_dir / "index.md"
    fm, _ = parse_frontmatter(index.read_text(encoding="utf-8"))
    title = fm.get("title") or catalog.title()
    fm["timestamp"] = fm.get("timestamp") or utc_now()
    body = f"# {title}\n\nConcepts in this catalog:\n\n"
    entries = []
    for p in sorted(cat_dir.glob("*.md")):
        if p.name == "index.md":
            continue
        fm_c, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        label = _catalog_label(fm_c, p)
        entries.append(f"- [{label}](/{catalog}/{p.name})")
    body += "\n".join(entries) + ("\n" if entries else "_None yet._\n")
    index.write_text(dump_frontmatter(fm) + "\n" + body, encoding="utf-8")


@contextlib.contextmanager
def _file_lock(target: Path):
    fh = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fh = open(target, "a+")
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except Exception:
            pass
        yield
    except OSError:
        yield
    finally:
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass


def append_log(bundle: Path, message: str) -> None:
    log = bundle / "log.md"
    with _file_lock(log):
        _append_log_locked(log, message)


def _append_log_locked(log: Path, message: str) -> None:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    entry = f"- {utc_now()}: {message}\n"
    if not log.is_file():
        log.write_text(
            f"---\ntitle: Change log\ndescription: PKC knowledge bundle log\ntimestamp: {utc_now()}\n---\n\n# Change log\n\n## {today}\n\n{entry}",
            encoding="utf-8",
        )
        return
    text = log.read_text(encoding="utf-8")
    heading = f"## {today}"
    if heading in text:
        text = text.replace(heading + "\n", heading + "\n\n" + entry, 1)
        text = re.sub(r"\n{3,}", "\n\n", text)
    else:
        text = text.rstrip() + f"\n\n{heading}\n\n{entry}"
    log.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def ensure_bundle(bundle: Path, title: str = "Project Knowledge") -> None:
    bundle.mkdir(parents=True, exist_ok=True)
    index = bundle / "index.md"
    if not index.is_file():
        catalogs_md = "\n".join(f"- [{c.title()}](/{c}/index.md)" for c in CATALOGS)
        content = f"""---
okf_version: "0.2"
title: {_fmt_scalar(title)}
description: Project knowledge capture bundle — institutional memory as an OKF graph.
timestamp: {utc_now()}
tags: [pkc, okf, knowledge]
---

# {title}

Continuous capture of meetings, experiments, discoveries, decisions, and work artifacts.

## Catalogs

{catalogs_md}

## Change log

See [log.md](/log.md).
"""
        index.write_text(content, encoding="utf-8")
    if not (bundle / "log.md").is_file():
        append_log(bundle, "Bundle created for Project Knowledge Capture")
    for cat in CATALOGS:
        ensure_catalog_index(bundle, cat)


def add_typed_link(
    concept_path: Path,
    target: str,
    rel: str,
    *,
    also_body: bool = True,
    body_label: str | None = None,
) -> str:
    if not concept_path.is_file():
        return "error"
    text = concept_path.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    links = fm.get("links") or []
    if not isinstance(links, list):
        links = []
    links = [l for l in links if isinstance(l, dict)]
    target_norm = target if target.startswith("/") else "/" + target
    for link in links:
        if link.get("target") == target_norm and link.get("rel") == rel:
            return "exists"
    links.append({"target": target_norm, "rel": rel})
    fm["links"] = links
    if also_body:
        label = body_label or Path(target_norm).stem.replace("-", " ").title()
        md_link = f"[{label}]({target_norm})"
        if target_norm not in body and md_link not in body:
            if "## Related" not in body and "## Links" not in body:
                body = body.rstrip() + f"\n\n## Related\n\n- {md_link} (`{rel}`)\n"
            else:
                body = body.rstrip() + f"\n- {md_link} (`{rel}`)\n"
    concept_path.write_text(dump_frontmatter(fm) + "\n" + body.rstrip() + "\n", encoding="utf-8")
    return "created"


def content_fingerprint(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:12]


def concept_ref(value: str, default_dir: str) -> str:
    v = value.strip()
    if v.startswith("/"):
        return v
    if "/" in v or v.endswith(".md"):
        return "/" + v.lstrip("./")
    return f"/{default_dir}/{slugify(v)}.md"


def path_for_type(concept_type: str, slug: str) -> str:
    directory = TYPE_TO_DIR.get(concept_type, "knowledge")
    return f"{directory}/{slug}.md"


# ── ripgrep accelerator (optional; never a dependency) ──────────────────

RG_ENV_VARS = ("PKC_RG_PATH", "OKF_RG_PATH", "SECOND_BRAIN_RG_PATH")

RG_INSTALL_HINTS = {
    "darwin": ["brew install ripgrep"],
    "linux": [
        "sudo apt-get install -y ripgrep",
        "sudo dnf install -y ripgrep",
        "cargo install ripgrep",
    ],
    "win32": ["winget install BurntSushi.ripgrep.MSVC"],
}

RG_DEFAULT_GLOBS = ["*.md", "!**/packs/**"]


def find_rg(*, env_vars: tuple[str, ...] = RG_ENV_VARS) -> str | None:
    """Return an rg binary path, or None.

    Override with PKC_RG_PATH / OKF_RG_PATH / SECOND_BRAIN_RG_PATH. An override
    that is set but unusable (missing, not executable, not on PATH) fails
    closed: rg is disabled rather than silently found on PATH. Operators and
    tests rely on that to turn rg off; research-graph uses the same rule.
    """
    for var in env_vars:
        override = (os.environ.get(var) or "").strip()
        if not override:
            continue
        p = Path(override)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p.resolve())
        found = shutil.which(override)
        if found:
            return found
        # Explicit override that is not usable: fail closed.
        return None
    return shutil.which("rg")


def rg_install_hints() -> list[str]:
    if sys.platform == "darwin":
        return list(RG_INSTALL_HINTS["darwin"])
    if sys.platform.startswith("linux"):
        return list(RG_INSTALL_HINTS["linux"])
    if sys.platform == "win32":
        return list(RG_INSTALL_HINTS["win32"])
    return ["cargo install ripgrep"]


def toolchain_report() -> dict[str, Any]:
    """Doctor/setup payload: python, rg, sqlite FTS5. Zero pip deps."""
    rg = find_rg()
    fts5 = False
    sqlite_version = None
    try:
        import sqlite3

        sqlite_version = sqlite3.sqlite_version
        con = sqlite3.connect(":memory:")
        opts = [row[0] for row in con.execute("pragma compile_options")]
        fts5 = any("FTS5" in opt.upper() for opt in opts)
        con.close()
    except Exception:
        pass
    return {
        "python": sys.version.split()[0],
        "rg": {
            "found": bool(rg),
            "path": rg,
            "hints": rg_install_hints(),
        },
        "sqlite": {"version": sqlite_version, "fts5": fts5},
    }


def is_concept_rel(rel: str) -> bool:
    """Same skip rules as iter_concepts, on a bundle-relative path. No filesystem."""
    rel = rel.replace("\\", "/").lstrip("/")
    if not rel:
        return False
    name = rel.rsplit("/", 1)[-1]
    lower = name.lower()
    if not (lower.endswith(".md") or lower.endswith(".markdown")):
        return False
    if name in {"index.md", "log.md"}:
        return False
    return "packs" not in rel.split("/")


def is_concept_path(bundle: Path, path: Path) -> bool:
    """Same skip rules as iter_concepts: not index.md, log.md, or packs/."""
    try:
        rel = path.resolve().relative_to(bundle.resolve()).as_posix()
    except ValueError:
        return False
    return is_concept_rel(rel)


def rg_list_files(
    root: Path,
    patterns: list[str],
    *,
    fixed_string: bool = False,
    ignore_case: bool = True,
    globs: list[str] | None = None,
    timeout: float = 30.0,
) -> list[Path] | None:
    """AND-intersect `rg -l` results.

    Returns None when rg is missing or the process fails (caller must full-scan).
    Returns [] when rg ran and matched nothing — that is a real empty hit set,
    not a fallback.
    """
    rg = find_rg()
    if not rg:
        return None
    terms = [p for p in patterns if p]
    if not terms:
        return None
    root = root.resolve()
    use_globs = list(RG_DEFAULT_GLOBS if globs is None else globs)
    matched: set[Path] | None = None
    for pat in terms:
        cmd = [rg, "-l", "--no-messages", "--color", "never"]
        if ignore_case:
            cmd.append("-i")
        if fixed_string:
            cmd.append("-F")
        for g in use_globs:
            cmd.extend(["--glob", g])
        cmd.extend(["--", pat, str(root)])
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        # 0 = hits, 1 = no matches, anything else = rg error → fall back
        if proc.returncode not in (0, 1):
            return None
        files: set[Path] = set()
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            p = Path(line)
            p = p.resolve() if p.is_absolute() else (root / p).resolve()
            files.add(p)
        matched = files if matched is None else (matched & files)
        if not matched:
            return []
    return sorted(matched or [])


def iter_concepts(bundle: Path) -> list[Path]:
    files: list[Path] = []
    skip_names = {"index.md", "log.md"}
    for p in sorted(bundle.rglob("*.md")):
        if p.name in skip_names:
            continue
        if "packs" in p.parts:
            continue
        files.append(p)
    return files


def parse_iso_date(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    s = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def resolve_author(explicit: str | None = None) -> str:
    """Fail-closed identity claim. Prefer --author, else SECOND_BRAIN_IDENTITY."""
    author = (explicit or os.environ.get("SECOND_BRAIN_IDENTITY") or "").strip()
    if not author:
        print(
            json.dumps(
                {
                    "error": "claim an identity first",
                    "hint": "pass --author or set SECOND_BRAIN_IDENTITY",
                }
            )
        )
        raise SystemExit(1)
    return author


def emit_write_event(
    bundle: Path,
    *,
    author: str,
    typ: str,
    dest: Path,
    host: str = "",
) -> Path | None:
    """Record a WriteEvent node for a successful knowledge write. Skip self."""
    if typ == "WriteEvent":
        return None
    try:
        rel = "/" + str(dest.relative_to(bundle)).replace("\\", "/")
    except ValueError:
        rel = "/" + dest.name
    event_id = f"{int(datetime.now(timezone.utc).timestamp())}-{secrets.token_hex(3)}"
    ev_rel = f"write-events/{event_id}.md"
    fm = {
        "type": "WriteEvent",
        "title": f"write {typ} {dest.name}",
        "status": "recorded",
        "timestamp": utc_now(),
        "author": author,
        "tags": ["write-event", typ.lower()],
        "links": [{"target": rel, "rel": "documents"}],
    }
    body = (
        f"# Write {typ}\n\n"
        f"- actor: `{author}`\n"
        f"- host: `{host or 'unknown'}`\n"
        f"- path: `{rel}`\n"
        f"- type: `{typ}`\n"
    )
    write_concept(bundle, ev_rel, fm, body, merge=False)
    ensure_catalog_index(bundle, "write-events", "Write Events")
    return bundle / ev_rel


def write_knowledge(
    bundle: Path,
    rel_path: str,
    frontmatter: dict[str, Any],
    body: str,
    *,
    author: str,
    host: str | None = None,
    merge: bool = True,
    create_only: bool = False,
    emit_event: bool = True,
    dry_run: bool = False,
) -> tuple[Path, str]:
    """Stamp author, write via write_concept, emit WriteEvent on created/updated.

    write_concept stays pure. Callers that own a knowledge write go through here.
    """
    if not (author or "").strip():
        resolve_author(author)
    fm = {**frontmatter, "author": author}
    path, action = write_concept(
        bundle, rel_path, fm, body, merge=merge, create_only=create_only, dry_run=dry_run
    )
    if not dry_run and emit_event and action in ("created", "updated"):
        emit_write_event(
            bundle,
            author=author,
            typ=str(fm.get("type") or "Concept"),
            dest=path,
            host=host if host is not None else os.environ.get("SECOND_BRAIN_HOST", ""),
        )
    return path, action


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PKC common utilities CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init-bundle")
    p_init.add_argument("--bundle", default="knowledge")
    p_init.add_argument("--title", default="Project Knowledge")
    p_init.add_argument("--repo", default=".")
    p_slug = sub.add_parser("slugify")
    p_slug.add_argument("text")
    p_root = sub.add_parser("resolve-root")
    p_root.add_argument("--repo", default=".")
    p_root.add_argument("--override", default=None)
    p_scrub = sub.add_parser("scrub")
    p_scrub.add_argument("--text", default=None)
    p_scrub.add_argument("--no-pii", action="store_true")
    p_scrub.add_argument("--file", default=None)
    args = parser.parse_args(argv)
    if args.cmd == "init-bundle":
        repo = Path(args.repo).resolve()
        bundle = resolve_knowledge_root(repo, args.bundle)
        ensure_bundle(bundle, args.title)
        print(bundle)
        return 0
    if args.cmd == "slugify":
        print(slugify(args.text))
        return 0
    if args.cmd == "resolve-root":
        print(resolve_knowledge_root(Path(args.repo).resolve(), args.override))
        return 0
    if args.cmd == "scrub":
        if args.file:
            raw = Path(args.file).read_text(encoding="utf-8")
        elif args.text is not None:
            raw = args.text
        else:
            raw = sys.stdin.read()
        clean, labels = scrub_text(raw, pii=not args.no_pii, secrets=True)
        if labels:
            print(f"# redacted: {', '.join(labels)}", file=sys.stderr)
        sys.stdout.write(clean)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
