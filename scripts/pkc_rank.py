#!/usr/bin/env python3
"""BM25 ranking plus a schema-derived keyword field for PKC search.

Default ranking of ``pkc_search.py`` (``--rank bm25``) since planning-board
#406. ``--rank terms`` keeps the legacy AND-matched term counts.

Matching is on whole word tokens with English stop words removed. Statistics
come from every note in the bundle. Trust and lifecycle frontmatter
(``status``, ``truth_state``, ``verified``, ``generated``, ``confidence``)
is metadata and is never scored, so an OKF migration that only rewrites those
keys cannot reorder results.

Why this exists: the second-brain retrieval lab (planning-board #344) tested
retrieval on a real private PKC brain (3,607 items) with 36 frozen questions
and a blind LLM judge. Two things helped:

1. BM25 over title + description + tags + key frontmatter fields + body, with
   Porter2 stemming (``okf_stem.py``) and OR semantics. A question rarely repeats every
   word of the note that answers it, so AND matching drops the right note.
2. A short, searched-only *keyword field* per note, built from what the PKC
   schemas already know: type (with aliases), people (attendees, deciders,
   owner, names in the body), dates (ISO and "Oct 21" forms, month names),
   ids (ticket / ADR / PR numbers, worklog_id, external_id, branch), meeting
   kind (status, standup, handoff, ...), status/severity/priority/level/kind,
   system names (acronyms, CamelCase), titles of linked projects / features /
   epics / meetings / decisions, and typed-link rel names. It is scored as
   its own BM25 field and added at a low weight (default 0.25). Weight 1.0
   crowded out the body match; 0.25 scored best.

Zero dependencies: stdlib only, like every PKC script.
"""

from __future__ import annotations

import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import okf_stem  # noqa: E402

# English stop words (the common NLTK list plus question words).
STOP = frozenset(
    """a about above after again against all am an and any are aren as at be because
been before being below between both but by can cannot could couldn did didn do does
doesn doing don down during each few for from further had hadn has hasn have haven
having he her here hers herself him himself his how i if in into is isn it its itself
just ll me more most my myself no nor not now of off on once only or other ought our
ours ourselves out over own re same shan she should shouldn so some such than that the
their theirs them themselves then there these they this those through to too under
until up ve very was wasn we were weren what when where which while who whom why will
with won would wouldn you your yours yourself yourselves""".split()
)

DEFAULT_KEYS_WEIGHT = 0.25


def stem(t: str) -> str:
    """Porter2 stem (``okf_stem``). Index and query both call this, so
    "meeting"/"meetings" and "decide"/"decided" land on one token."""
    return okf_stem.stem(t)


# A ticket-style reference (IF-123, PR-123, JIRA-42) is one token, matched whole.
# Its letter part can be a stop word ("if"), so it is taken out before the word
# split; otherwise IF-123 shrinks to "123" and PR-123 or "if 123 rows" match it.
_REF = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9]{0,15}-\d+(?![A-Za-z0-9_-])")


def tokenize(text: str) -> list[str]:
    refs = [m.group(0).lower() for m in _REF.finditer(text)]
    rest = _REF.sub(" ", text).lower()
    return refs + [stem(t) for t in re.findall(r"[a-z0-9]+", rest) if t not in STOP and len(t) > 1]


class BM25:
    def __init__(self, corpus: dict[str, list[str]], k1: float = 1.5, b: float = 0.75):
        self.docs = corpus
        self.k1, self.b = k1, b
        self.avgdl = sum(len(t) for t in corpus.values()) / max(1, len(corpus)) or 1.0
        df = Counter(t for toks in corpus.values() for t in set(toks))
        n = len(corpus)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.tf = {p: Counter(toks) for p, toks in corpus.items()}

    def score(self, q: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        qset = [t for t in dict.fromkeys(q) if t in self.idf]
        if not qset:
            return out
        for p, tf in self.tf.items():
            dl = len(self.docs[p])
            s = 0.0
            for t in qset:
                f = tf.get(t, 0)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            if s:
                out[p] = s
        return out


# ---------------------------------------------------------------- keyword field

MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]
TYPE_ALIASES = {
    "meeting": "meeting call sync discussion",
    "decisionrecord": "decision decided adr record",
    "decision": "decision decided",
    "bug": "bug defect issue",
    "task": "task todo work",
    "subtask": "subtask task",
    "experiment": "experiment trial test",
    "question": "question open",
    "discovery": "discovery finding",
    "codechange": "pr pull request change",
    "ticketlink": "ticket",
}
# Whole words only: "call" must not fire on "recall", "sync" on "async",
# "demo" on "demonstrate", "review" on "preview".
MEETING_KINDS = re.compile(
    r"(?<![a-z0-9])(?:status|standup|stand-up|sync|touchbase|touch-base|walkthrough|walk-through|review|retro|"
    r"retrospective|planning|handoff|hand-off|kickoff|kick-off|demo|one-on-one|1:1|interview|"
    r"workshop|agenda|email|call|check-in)s?(?![a-z0-9])"
)
STOPCAP = set(
    """The A An And Or But If When Where What Who Why How This That These Those It Its We Our
You Your They Their He She His Her I Not No Yes Do Does Did Is Are Was Were Be Been Has Have
Had Will Would Should Can Could May Might Must For From To In On At By Of With Without As Use
Used Until After Before Also Then Than So Each Every All Any Some One Two Three Note Notes
Decision Context Consequences Status Date Summary Open Done Next See Source Related Linked
Update Example""".split()
)
DATE_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)")
_MON = "|".join(m[:3] for m in MONTHS)
DATE_TXT = re.compile(
    r"\b(\d{1,2})\s+(" + _MON + r")[a-z]*\.?\s*(20\d\d)?|\b(" + _MON + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b",
    re.I,
)
IDS = re.compile(r"\b(?:AB|ADO|PR|ADR)[-#\s]?#?\d+\b|#\d{2,}\b|\b[A-Z]{2,}-\d+\b")
PERSON = re.compile(r"\b([A-Z][a-z]+)\s+([A-Z][a-z]+(?:-[A-Z][a-z]+)?)\b")
ACRO = re.compile(r"\b[A-Z][A-Z0-9]{1,6}s?\b")
CAMEL = re.compile(r"\b[A-Z][a-z]+[A-Z][A-Za-z]+\b")
CAPWORD = re.compile(r"\b[A-Z][a-z]{2,}\b")
NAME_TYPES = {"project", "feature", "epic", "story", "meeting", "decisionrecord"}
PEOPLE_FIELDS = ("attendees", "deciders", "owner", "owners", "assignee", "reporter", "author", "participants")
DATE_FIELDS = ("date", "timestamp", "merged_at", "due", "created", "updated")
ID_FIELDS = ("external_id", "worklog_id", "pr_number", "wiki_key", "branch", "parent", "id")
# Workflow fields only. Lifecycle and trust keys (status, truth_state,
# verified, generated, confidence) are OKF metadata, not content (#406).
STATUS_FIELDS = ("severity", "priority", "level", "kind")
SUMMARY_FIELDS = (
    "date", "attendees", "owner", "author", "severity", "priority",
    "result", "conclusion", "hypothesis", "version", "merged_at", "pr_number",
)


def as_text(v: Any) -> str:
    """Frontmatter value as plain text. An unquoted scalar holding ": " comes back
    from the mini-parser as a one-key dict; rejoin it instead of printing a dict."""
    if v is None:
        return ""
    if isinstance(v, dict):
        return "; ".join(f"{k}: {as_text(x)}" if x not in (None, "") else str(k) for k, x in v.items())
    if isinstance(v, list):
        return ", ".join(as_text(x) for x in v)
    return str(v)


def _as_list(v: Any) -> list[str]:
    if isinstance(v, list):
        return [" ".join(map(str, x.values())) if isinstance(x, dict) else str(x) for x in v]
    return [str(v)] if v not in (None, "") else []


def _date_tokens(y: str, m: int, d: int) -> list[str]:
    if not 1 <= m <= 12:
        return []
    mn = MONTHS[m - 1]
    out = [mn, mn[:3], str(d), f"{mn}{d}"]
    return out + ([f"{y}-{m:02d}-{d:02d}", f"{y}-{m:02d}", y] if y else [])


def keyword_text(fm: dict[str, Any], body: str, links: Iterable[dict[str, str]], titles: dict[str, tuple[str, str]]) -> str:
    """Searched-only keyword field for one note. ``titles`` maps path -> (type, title)."""
    title = as_text(fm.get("title"))
    ctype = str(fm.get("type") or "").lower()
    out: list[str] = []
    if ctype:
        out += [ctype] + TYPE_ALIASES.get(ctype, "").split()
    # people
    for f in PEOPLE_FIELDS:
        for v in _as_list(fm.get(f)):
            out += [p for p in re.split(r"[-_\s.]+", re.sub(r"<.*?>", "", v)) if p and not p.isdigit()]
    for a, b in PERSON.findall(body + " " + title):
        if a not in STOPCAP and b not in STOPCAP and a.lower() not in MONTHS and b.lower() not in MONTHS and not a.endswith("ed"):
            out += [a, b, f"{a}_{b}"]
    # dates
    for f in DATE_FIELDS:
        for v in _as_list(fm.get(f)):
            for y, m, d in DATE_ISO.findall(v):
                out += _date_tokens(y, int(m), int(d))
    head = title + " " + body[:4000]
    for y, m, d in DATE_ISO.findall(head):
        out += _date_tokens(y, int(m), int(d))
    for d1, m1, y1, m2, d2 in DATE_TXT.findall(head):
        mi = [x[:3] for x in MONTHS].index((m1 or m2)[:3].lower()) + 1
        out += _date_tokens(y1 or "", mi, int(d1 or d2))
    # ids
    for f in ID_FIELDS:
        for v in _as_list(fm.get(f)):
            out += [v.lower()] + re.split(r"[-_/#\s]+", v.lower())
    for m in IDS.findall(title + " " + body):
        m = m.strip()
        out += [m.lower(), re.sub(r"[-#\s]", "", m.lower()), re.sub(r"\D", "", m)]
    # meeting kind
    out += [m.replace("-", "") for m in MEETING_KINDS.findall((title + " " + as_text(fm.get("description"))).lower())]
    # status-like fields
    for f in STATUS_FIELDS:
        for v in _as_list(fm.get(f)):
            out += re.findall(r"[a-z0-9]+", v.lower())[:3]
    # systems / products
    sys_txt = title + " " + body[:6000]
    out += [a for a in ACRO.findall(sys_txt) if a not in STOPCAP]
    out += CAMEL.findall(sys_txt)
    # linked project / feature / epic / meeting / decision names, and rel names
    for link in links:
        tgt = titles.get(link.get("target", ""))
        if tgt and tgt[0] in NAME_TYPES:
            out.append(tgt[1])
        out.append(link.get("rel", ""))
    out += [w for w in CAPWORD.findall(title) if w not in STOPCAP]
    return " ".join(str(x) for x in out if x)


def summary_text(fm: dict[str, Any], links: Iterable[dict[str, str]], titles: dict[str, tuple[str, str]]) -> str:
    parts = [as_text(fm.get("title")), as_text(fm.get("description")), as_text(fm.get("tags"))]
    for k in SUMMARY_FIELDS:
        v = fm.get(k)
        if v:
            parts.append(f"{k} {' '.join(_as_list(v))}")
    for link in links:
        tgt = titles.get(link.get("target", ""))
        if tgt:
            parts.append(f"{link.get('rel', '')} {tgt[1]}")
    return " | ".join(p for p in parts if p)


COORD_POWER = 2


def rank(
    notes: dict[str, dict[str, Any]],
    query: str,
    *,
    keys_weight: float = DEFAULT_KEYS_WEIGHT,
) -> list[tuple[str, float]]:
    """Rank notes for a query. ``notes`` maps path -> {fm, body, links}.

    Returns (path, score) pairs, best first, score > 0 only.
    """
    titles = {p: (str(n["fm"].get("type") or "").lower(), as_text(n["fm"].get("title"))) for p, n in notes.items()}
    main = BM25({p: tokenize(summary_text(n["fm"], n["links"], titles) + "\n" + n["body"]) for p, n in notes.items()})
    q = tokenize(query)
    scores = main.score(q)
    keys = None
    if keys_weight > 0:
        keys = BM25({p: tokenize(keyword_text(n["fm"], n["body"], n["links"], titles)) for p, n in notes.items()})
        for p, v in keys.score(q).items():
            scores[p] = scores.get(p, 0.0) + keys_weight * v
    # Coordination (#406 lab score, L2d): OR-semantics BM25 let a page holding
    # one rare query word outrank the page holding all of them, which the old
    # AND ranker found first. Each score is scaled by the share of the query's
    # known words the page holds, squared (COORD_POWER), which keeps the old
    # AND ranker's preference while still ranking partial matches (words
    # absent from the bundle do not count).
    known = [t for t in dict.fromkeys(q) if t in main.idf or (keys is not None and t in keys.idf)]
    if len(known) > 1:
        for p in scores:
            held = set(main.tf.get(p, ())) | (set(keys.tf.get(p, ())) if keys is not None else set())
            scores[p] *= (sum(1 for t in known if t in held) / len(known)) ** COORD_POWER
    return sorted(((p, s) for p, s in scores.items() if s > 0), key=lambda x: (-x[1], x[0]))
