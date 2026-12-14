#!/usr/bin/env bash
# Run everything .github/workflows/{ci,worklog}.yml run, locally.
#
# Exists because GitHub Actions stopped producing runs on 2026-08-05 and
# releases needed a verifiable gate in the meantime. Keep it in step with
# the workflows: if you add a CI step there, add it here.
#
# Usage: tools/ci-local.sh          (from the repo root)
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"
CI_AUTHOR=claude-code/lumenfield-detector

pass=0; fail=0
step() {
  local name="$1"; shift
  if out=$("$@" 2>&1); then
    printf '  ok    %s\n' "$name"; pass=$((pass+1))
  else
    printf '  FAIL  %s\n' "$name"; printf '%s\n' "$out" | sed 's/^/          /' | tail -15
    fail=$((fail+1))
  fi
}

BUNDLE=sample-knowledge
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

# #82: an unparseable workflow fails at startup with zero jobs, so CI reports
# nothing and every PR still looks green. The workflow cannot check itself --
# this is the only gate that runs before the push.
echo "== workflows =="
step "workflows parse" python3 -c "import glob,yaml; fs=sorted(glob.glob('.github/workflows/*.yml')); assert fs, 'no workflows found'; [yaml.safe_load(open(f)) for f in fs]"

echo "== unit tests =="
step "test_pkc.py" python3 tests/test_pkc.py
step "test_isolation.py" python3 tests/test_isolation.py
step "test_concept_schemas.py" python3 tests/test_concept_schemas.py
step "test_trust_v03.py" python3 tests/test_trust_v03.py

echo "== compile =="
step "py_compile all scripts" bash -c 'python3 -m py_compile scripts/pkc_*.py scripts/okf_stem.py scripts/brain_session.py'

echo "== bundle health =="
step "validate $BUNDLE"  python3 scripts/pkc_validate.py --bundle "$BUNDLE"
step "doctor $BUNDLE"    python3 scripts/pkc_doctor.py --bundle "$BUNDLE"

echo "== golden pack =="
step "pack >=5 nodes" bash -c "
  python3 scripts/pkc_pack.py features/user-authentication.md --bundle $BUNDLE --hops 2 --json > $TMP/pack.json
  python3 -c \"import json;d=json.load(open('$TMP/pack.json'));assert d['node_count']>=5,d\""
step "tiny <=8 nodes, 1 hop" bash -c "
  python3 scripts/pkc_pack.py features/user-authentication.md --bundle $BUNDLE --tiny --json > $TMP/tiny.json
  python3 -c \"import json;d=json.load(open('$TMP/tiny.json'));assert d['node_count']<=8 and d['hops']==1,d\""
step "mermaid emits flowchart" bash -c "
  python3 scripts/pkc_pack.py features/user-authentication.md --bundle $BUNDLE --mermaid | grep -q flowchart"
step "summary card, no mermaid" bash -c "
  python3 scripts/pkc_pack.py features/user-authentication.md --bundle $BUNDLE --tiny --summary > $TMP/summary.md
  python3 -c \"
import pathlib
t=pathlib.Path('$TMP/summary.md').read_text()
assert '## Pack summary' in t, t[:400]
assert 'flowchart' not in t
assert '## Nodes (ranked)' not in t
\""
step "summary json fields" bash -c "
  python3 scripts/pkc_pack.py features/user-authentication.md --bundle $BUNDLE --tiny --summary --json > $TMP/summary.json
  python3 -c \"
import json
d=json.load(open('$TMP/summary.json'))
assert d['node_count']<=8 and d['hops']==1, d
assert d.get('summary_markdown','').startswith('## Pack summary')
assert d.get('lead_nodes') and d.get('edge_count')==len(d['edges'])
assert all(not n.get('body') for n in d['nodes'])
\""

echo "== ingestion fixtures =="
step "action items" bash -c "
  python3 scripts/pkc_action_items.py meetings/2026-08-03-auth-design.md --bundle $BUNDLE \
    | grep -qi 'implement\|document'"
step "transcript scrub" bash -c "
  python3 scripts/pkc_transcript.py --file tests/fixtures/transcript_speakers.txt --json \
    | python3 -c \"import json,sys;d=json.load(sys.stdin);assert d['redactions'] or 'REDACTED' in d['notes']\""
step "PR fixture" python3 scripts/pkc_pr_capture.py --json-file tests/fixtures/pr.json \
    --repo "$TMP/pr" --implements user-authentication --author "$CI_AUTHOR"

echo "== query surfaces =="
step "search" bash -c "
  python3 scripts/pkc_search.py JWT --bundle $BUNDLE --json \
    | python3 -c \"import json,sys; d=json.load(sys.stdin); assert d['count']>=1; assert d['engine'] in ('index','rg','scan')\""
step "search bm25" bash -c "
  python3 scripts/pkc_search.py 'why JWT refresh cookies' --bundle $BUNDLE --rank bm25 --json \
    | python3 -c \"import json,sys; d=json.load(sys.stdin); assert d['count']>=1; assert '/decisions/use-jwt-for-session.md' in [r['path'] for r in d['results'][:3]]\""
step "index" bash -c "
  python3 scripts/pkc_index.py status --bundle $BUNDLE --json \
    | python3 -c \"import json,sys; d=json.load(sys.stdin); assert d['fts5'] is True\""
step "digest" bash -c "
  python3 scripts/pkc_digest.py --bundle $BUNDLE --days 3650 --json \
    | python3 -c \"import json,sys;assert 'open_questions' in json.load(sys.stdin)\""
step "release notes" bash -c "python3 scripts/pkc_release_notes.py --bundle $BUNDLE | grep -qi release"
step "thread capture" bash -c "
  python3 scripts/pkc_thread.py --file tests/fixtures/thread_slack.txt --json \
    | python3 -c \"import json,sys;assert json.load(sys.stdin)['attendees']\""
step "ADR import" bash -c "
  python3 scripts/pkc_adr_import.py --from tests/fixtures/adr --repo $TMP/adr --dry-run | grep -q proposed"

echo "== auto-context hook =="
# Two jobs: inject on a Feature, stay silent otherwise. Silence is the half a
# regression breaks invisibly, so it is asserted rather than assumed.
step "injects a tiny pack on a Feature" bash -c "
  python3 scripts/pkc_auto_context.py --bundle $BUNDLE \
    --prompt 'recap features/user-authentication.md' > $TMP/inject.json
  python3 -c \"import json; c=json.load(open('$TMP/inject.json'))['hookSpecificOutput']; \
    assert c['hookEventName']=='UserPromptSubmit', c; \
    assert 'User authentication' in c['additionalContext']\""
step "silent on an unrelated prompt" bash -c "
  test -z \"\$(python3 scripts/pkc_auto_context.py --bundle $BUNDLE \
    --prompt 'run the tests and fix what breaks')\""

echo "== materialize idempotency =="
step "second run reports 0 created" bash -c "
  python3 scripts/pkc_materialize.py --repo $TMP/mat --bundle knowledge --fold tests/fixtures/fold.json --author $CI_AUTHOR >/dev/null
  python3 scripts/pkc_materialize.py --repo $TMP/mat --bundle knowledge --fold tests/fixtures/fold.json --author $CI_AUTHOR \
    | grep -q '0 created'"
# `0 created` was true before incremental materialize existed. `unchanged`
# (short-circuited on fingerprint) vs `skipped` (rendered, then discarded) is
# the distinction that actually proves nothing was rendered.
step "re-materialize renders nothing" bash -c "
  python3 scripts/pkc_materialize.py --repo $TMP/mat --bundle knowledge \
    --fold tests/fixtures/fold.json --json --author $CI_AUTHOR > $TMP/mat3.json
  python3 -c \"import json; r=json.load(open('$TMP/mat3.json'))['results']; \
    a={x['action'] for x in r}; assert a == {'unchanged'}, a\""

# Rendering nothing is not the same as writing nothing: every catalog index
# and log.md were rewritten on every run regardless.
step "re-materialize leaves the bundle byte-identical" bash -c "
  git -C $TMP/mat init -q
  git -C $TMP/mat add -A
  git -C $TMP/mat -c user.email=ci@example.com -c user.name=ci commit -qm baseline
  python3 scripts/pkc_materialize.py --repo $TMP/mat --bundle knowledge \
    --fold tests/fixtures/fold.json --author $CI_AUTHOR
  dirty=\$(git -C $TMP/mat status --porcelain)
  if [ -n \"\$dirty\" ]; then echo \"dirtied:\"; echo \"\$dirty\"; exit 1; fi"

echo "== worklog invariants =="
step "hooks/pre-commit" env WORKLOG_SKIP_BRANCH_GUARD=1 hooks/pre-commit
step "commit-msg on commits vs origin/main" bash -c '
  for sha in $(git rev-list --no-merges origin/main..HEAD); do
    git log -1 --format=%B "$sha" > "'"$TMP"'/msg"
    hooks/commit-msg "'"$TMP"'/msg" || { echo "bad message on $sha"; exit 1; }
  done'

echo
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ] || exit 1
