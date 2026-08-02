#!/usr/bin/env bash
# Verify claim-to-source. Exit 0 means the tool genuinely works.
#
# No section is allowed to skip quietly. Where a section needs something outside this
# repository (a browser, Europe PMC, a local Ollama) it fails and names the environment
# variable that says "yes, I know, accept it". A skipped check reports the same success as
# one that ran, and that is the failure mode this whole project is about.

set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

fail=0
pass() { printf '  ok    %s\n' "$1"; }
bad()  { printf '  FAIL  %s\n' "$1"; fail=1; }

CLI=(python3 -m claim_to_source --color never)

expect_exit() {
  local want="$1" label="$2"; shift 2
  "$@" >/dev/null 2>&1
  local got=$?
  if [ "$got" = "$want" ]; then pass "$label (exit $got)"; else bad "$label (want $want, got $got)"; fi
}

echo "1. unit tests, hermetic"
# The count is asserted so a test file that stops being collected is visible rather than
# quietly halving the suite.
EXPECTED_TESTS=104
out=$(python3 -m unittest discover -s tests -t . -q 2>&1)
code=$?
ran=$(printf '%s\n' "$out" | sed -n 's/^Ran \([0-9]*\) tests.*/\1/p')
printf '%s\n' "$out" | tail -3
if [ "$code" = 0 ]; then pass "unit tests"; else bad "unit tests"; fi
if [ "$ran" = "$EXPECTED_TESTS" ]; then
  pass "$ran tests ran, which is the number this script expects"
else
  bad "$ran tests ran, expected $EXPECTED_TESTS; update EXPECTED_TESTS in scripts/verify.sh"
fi

echo
echo "2. end to end exit codes, replayed from the committed Europe PMC cache"
expect_exit 1 "a mouse study reported as a human result"   "${CLI[@]}" fixtures/articles/mouse-as-human.html
expect_exit 1 "cells in a dish reported as a human result" "${CLI[@]}" fixtures/articles/in-vitro-as-human.html
expect_exit 1 "an association reported as cause"           "${CLI[@]}" fixtures/articles/causal-from-cohort.html
expect_exit 1 "an overstated relative risk"                "${CLI[@]}" fixtures/articles/relative-risk.html
expect_exit 1 "a null trial reported as positive"          "${CLI[@]}" fixtures/articles/contradicted.html
expect_exit 1 "a claim attributed to a study that never mentions it" \
                                                           "${CLI[@]}" fixtures/articles/fabricated-attribution.html
expect_exit 2 "four claims that cannot be checked are exit 2, not exit 1" \
                                                           "${CLI[@]}" fixtures/articles/unchecked.html
expect_exit 0 "the faithful control article passes"        "${CLI[@]}" fixtures/articles/well-sourced.html
expect_exit 3 "a missing article file is a tool error"     "${CLI[@]}" fixtures/articles/nope.html

echo
echo "2b. a real published article, offline, from the committed snapshot"
# fixtures/real/ holds one NIH news release. It found a false positive that none of the
# written fixtures did, so it is checked on every run rather than kept as an anecdote.
expect_exit 2 "the NIH release is exit 2 (nothing unsupported, most claims uncited)" \
  "${CLI[@]}" fixtures/real/nih-prediabetes-multimorbidity.html
if "${CLI[@]}" fixtures/real/nih-prediabetes-multimorbidity.html 2>&1 | grep -q "DIRECTION_CONTRADICTED"; then
  bad "the tool accuses a faithful press release of contradicting its own source"
else
  pass "no false DIRECTION_CONTRADICTED on the real article"
fi

echo
echo "3. the corpus is not one-sided"
# A checker that says NOT SUPPORTED for everything would satisfy most of section 2.
if python3 - <<'PY'
import json, subprocess, sys, glob
files = sorted(glob.glob("fixtures/articles/*.html"))
out = subprocess.run([sys.executable, "-m", "claim_to_source", "--json", "--color", "never"]
                     + files, capture_output=True, text=True)
data = json.loads(out.stdout)
counts = {"SUPPORTED": 0, "NOT SUPPORTED": 0, "NOT CHECKED": 0}
for r in data["reports"]:
    for c in r["claims"]:
        counts[c["verdict"]["status"]] += 1
print(f"  {counts}")
assert all(v > 0 for v in counts.values()), "the corpus produced only some statuses"
assert counts["SUPPORTED"] >= 5, "too few supported claims for the control to mean anything"
PY
then pass "all three statuses appear, including supported claims"
else bad "the corpus is one-sided"; fi

echo
echo "4. the model backend, replayed from fixtures/llm-cache with the model unreachable"
# Without this section --backend model could be broken and nothing would notice, because
# the only thing exercising it would be a live model.
MODELCLI=("${CLI[@]}" --backend model --model-cache fixtures/llm-cache)
expect_exit 1 "model backend: the mouse article"     "${MODELCLI[@]}" fixtures/articles/mouse-as-human.html
expect_exit 0 "model backend: the control article"   "${MODELCLI[@]}" fixtures/articles/well-sourced.html
expect_exit 2 "model backend: the unchecked article" "${MODELCLI[@]}" fixtures/articles/unchecked.html

echo
echo "5. the independent recount (shares no code with claim_to_source)"
if grep -q "claim_to_source" scripts/independent_check.py && \
   grep -qE "^\s*(import|from)\s+claim_to_source" scripts/independent_check.py; then
  bad "the independent checker imports claim_to_source, so it is not independent"
else
  pass "the independent checker imports nothing from claim_to_source"
fi
if out=$(python3 scripts/independent_check.py 2>&1); then
  printf '%s\n' "$out" | tail -1
  pass "independent recount agrees"
else
  printf '%s\n' "$out" | tail -12
  bad "independent recount disagrees"
fi

echo
echo "6. the published page and the README regenerate"
if python3 scripts/build_page.py --check; then
  pass "docs/index.html and the README corpus block match a fresh run"
else
  bad "docs/index.html or the README corpus block is stale: run scripts/build_page.py"
fi
# The README is a claim like any other.
if [ -f README.md ] && grep -q "^## Status" README.md; then
  pass "README has a Status section"
else
  bad "README has no Status section"
fi
# Anchored to the start of a line, so the FAIL message below cannot satisfy the check by
# quoting the string it is looking for.
if grep -qE "^VERIFY OK" README.md; then
  pass "the README's Status section carries this script's own success line"
elif [ "${CTS_README_BOOTSTRAP:-}" = "1" ]; then
  echo "  BOOTSTRAP  the README Status check is suspended for this run only, so that a"
  echo "             first genuine passing run exists to paste. Run this script again"
  echo "             with no environment overrides and paste THAT output."
else
  bad "the README's Status section does not carry a passing run of this script"
fi
# Placeholder text, but only in the README's own prose. The Status section quotes this
# script's output verbatim, and a plain grep matched the very line reporting the result.
if python3 - <<'PYPROSE'
import pathlib, re, sys
text = pathlib.Path("README.md").read_text(encoding="utf-8")
prose = re.sub(r"```.*?```", "", text, flags=re.S)
hits = [m.group(0) for m in re.finditer(r"TODO|FIXME|XXX|replace with a real|lorem ipsum",
                                        prose, re.I)]
if hits:
    print("  placeholder text in the README prose: " + ", ".join(hits[:5]))
sys.exit(1 if hits else 0)
PYPROSE
then pass "no placeholder text in the README's prose"
else bad "the README still contains placeholder text"; fi

echo
echo "7. no secrets, no absolute home paths, no unreadable files"
# grep -I skips any file containing a NUL, and reports the same "clean" as a file it read.
# So the scan for unreadable bytes comes FIRST and is done in Python, because grep -P is
# not available on every box here and returns no matches while Python finds the byte.
if python3 - <<'PY'
import pathlib, subprocess, sys
files = subprocess.run(["git", "ls-files", "-z"], capture_output=True).stdout.split(b"\0")
bad = []
for name in files:
    if not name:
        continue
    p = pathlib.Path(name.decode())
    if not p.is_file():
        continue
    data = p.read_bytes()
    ctrl = sorted({c for c in data if c < 9 or 13 < c < 32 or c == 11 or c == 12})
    if ctrl:
        bad.append(f"{p}: control bytes {ctrl}")
for b in bad:
    print("  " + b)
sys.exit(1 if bad else 0)
PY
then pass "no tracked file carries a NUL or other control byte, so the text scans below can read every one"
else bad "a tracked file carries a control byte; grep -I will skip it and report clean"; fi

if git ls-files -z | xargs -0 grep -nIE '/home/[a-z][a-z0-9_-]*/' 2>/dev/null; then
  bad "a tracked file contains an absolute home path"
else
  pass "no absolute home paths in tracked files"
fi
# Case-sensitive on purpose: AWS key ids are uppercase by definition, and a
# case-insensitive sweep matches ordinary base64. The leading (^|[^A-Za-z0-9-]) matters
# too: a bare sk- matched the middle of the URL slug
# "lowered-risk-developing-multiple-chronic-conditions" in a real committed page.
SECRET_RE='(^|[^A-Za-z0-9-])sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|gh[pousr]_[A-Za-z0-9]{36,}|AKIA[0-9A-Z]{16}'
if git ls-files -z | xargs -0 grep -nIE "$SECRET_RE" 2>/dev/null; then
  bad "a tracked file contains a credential-shaped string"
else
  pass "no credential-shaped strings in tracked files"
fi
# The scan needs its own control. A regex that matches nothing reports exactly the same
# clean result as a repository with no secrets in it. The bait is assembled at runtime from
# a template so no complete credential pattern is ever written to disk.
BAIT_DIR=$(mktemp -d)
python3 - "$BAIT_DIR" <<'PYBAIT'
import pathlib, sys
out = pathlib.Path(sys.argv[1])
parts = {"a": "sk-", "b": "A" * 24, "c": "ghp_", "d": "b" * 36, "e": "AKIA", "f": "Q" * 16}
(out / "bait.txt").write_text(
    f"key={parts['a']}{parts['b']}\ntoken={parts['c']}{parts['d']}\naws={parts['e']}{parts['f']}\n"
)
(out / "clean.txt").write_text("lowered-risk-developing-multiple-chronic-conditions\n")
PYBAIT
# grep -c prints a count even when it exits 1, so `|| echo 0` would append a second
# number and turn "0" into "0 0", which then fails a numeric comparison for the wrong
# reason. That happened here.
hits=$(grep -cIE "$SECRET_RE" "$BAIT_DIR/bait.txt" 2>/dev/null)
misfires=$(grep -cIE "$SECRET_RE" "$BAIT_DIR/clean.txt" 2>/dev/null)
rm -rf "$BAIT_DIR"
if [ "$hits" -ge 3 ] && [ "$misfires" = 0 ]; then
  pass "the credential scan catches all three bait patterns and does not fire on a URL slug"
else
  bad "the credential scan matched $hits/3 bait lines and misfired $misfires times, so a clean result from it means nothing"
fi
big=$(git ls-files | xargs -r du -k 2>/dev/null | awk '$1 > 1024 {print $2}')
if [ -z "$big" ]; then pass "no tracked file over 1 MB"; else bad "large tracked files: $big"; fi

echo
echo "8. the page in a real browser"
# A page's whole inline script can fail to parse while every Python test passes, so this
# loads it, measures it at 390px, and asserts on numbers only the script can have written.
if command -v node >/dev/null 2>&1; then
  if node scripts/check_page.mjs; then
    pass "browser check"
  else
    rc=$?
    if [ "$rc" = 2 ] && [ "${CTS_ALLOW_NO_BROWSER:-}" = "1" ]; then
      echo "  ACCEPTED  no playwright-core, and CTS_ALLOW_NO_BROWSER=1 was set."
      echo "            Sections 1 to 7 never load docs/index.html in a browser."
    else
      bad "browser check (exit $rc). Install playwright-core, or set CTS_ALLOW_NO_BROWSER=1 to accept that nothing loaded the page"
    fi
  fi
else
  bad "node is not installed, so nothing loaded docs/index.html. Install node, or set CTS_ALLOW_NO_BROWSER=1"
fi

echo
echo "9. live Europe PMC"
# Everything above replays a committed cache, so the code that actually talks to Europe PMC
# is untested until here. A stub returning nothing would leave sections 1 to 8 green.
if curl -sf -m 25 -o /dev/null -A "claim-to-source/verify" \
     "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=EXT_ID:26551272%20AND%20SRC:MED&format=json"; then
  if python3 - <<'PY'
import sys, tempfile
from claim_to_source.sources import CachedSourceStore, Citation, HttpFetcher
from claim_to_source.evidence import profile_source
with tempfile.TemporaryDirectory() as d:
    fetcher = HttpFetcher()
    store = CachedSourceStore(d, fetcher)          # empty cache, so it must fetch
    res = store.lookup(Citation("pmid", "26551272"))
    assert res.outcome == "found", res.outcome
    assert fetcher.calls == 1, f"expected one live call, made {fetcher.calls}"
    p = profile_source(res.record)
    assert p.sample_size == 9361, p.sample_size
    assert p.design == "rct", p.design
    assert any(abs(r.value - 0.75) < 1e-9 for r in p.ratios), p.ratios
    assert p.absolute_rates and abs(p.absolute_rates[0].control - 0.0219) < 1e-9
    # a live lookup of something that does not exist must not come back "found"
    miss = store.lookup(Citation("doi", "10.9999/journal-of-invented-results.2024.00777"))
    assert miss.outcome == "not_found", miss.outcome
print("  live: SPRINT resolved from the network with n=9361, HR 0.75, 2.19%/yr baseline")
PY
  then pass "live Europe PMC lookup, plus a negative control that resolves to nothing"
  else bad "live Europe PMC lookup"; fi
else
  if [ "${CTS_ALLOW_OFFLINE:-}" = "1" ]; then
    echo "  ACCEPTED  Europe PMC unreachable, and CTS_ALLOW_OFFLINE=1 was set."
    echo "            Nothing in this run exercised the network path."
  else
    bad "Europe PMC is unreachable, so the live path was never exercised (set CTS_ALLOW_OFFLINE=1 to accept that)"
  fi
fi

echo
echo "10. live ollama, including the empty-response gate against a real model"
OLLAMA_URL="${OLLAMA_HOST:-http://localhost:11434}"
if curl -sf -m 8 -o /dev/null "$OLLAMA_URL/api/tags"; then
  if python3 - <<'PY'
import sys
from claim_to_source.llm import DEFAULT_MODEL, ModelEmptyResponse, OllamaClient, probe

names = probe()
model = DEFAULT_MODEL if DEFAULT_MODEL in names else None
if model is None:
    print(f"  {DEFAULT_MODEL} is not pulled; available: {names[:6]}")
    sys.exit(1)

CLAIM = "A tighter blood pressure target lowered cardiovascular events."
SOURCE = ("A Randomized Trial of Intensive versus Standard Blood-Pressure Control. "
          "We randomly assigned 9361 persons to a systolic target of less than 120 mm Hg "
          "or less than 140 mm Hg. The rate of the primary outcome was 1.65% per year "
          "versus 2.19% per year.")

# 1. the model answers at all
client = OllamaClient(model=model, allow_network=True)
out = client.judge(CLAIM, SOURCE)
assert out["label"] in {"SUPPORTED", "NOT_IN_SOURCE", "UNCLEAR"}, out
assert client.stats.empty_responses == 0, client.stats.to_dict()
print(f"  live: {model} answered {out['label']!r} in "
      f"{len(client.stats.attempts)} attempt(s)")

# 2. the gate, forced. Every rung gets a thinking budget and almost no room to answer,
#    which is exactly the shape that produces content "" with done_reason "length".
#    This must raise. A tool that scored the empty string here would score every claim
#    that hit this condition on nothing at all.
starved = OllamaClient(model=model, allow_network=True)
starved.LADDER = (("low", 8), ("low", 8), ("low", 8))
try:
    starved.judge(CLAIM, SOURCE)
except ModelEmptyResponse as exc:
    reasons = [a.done_reason for a in starved.stats.attempts]
    chars = [a.content_chars for a in starved.stats.attempts]
    assert starved.stats.empty_responses == 3, starved.stats.to_dict()
    assert chars == [0, 0, 0], chars
    print(f"  live: starved of tokens the model returned {chars} chars with "
          f"done_reason {reasons}, and the gate raised instead of scoring it")
else:
    print("  live: the starved client returned a label, so the gate was never exercised")
    sys.exit(1)
PY
  then pass "live ollama: a real answer, and the empty-response gate proved on a real model"
  else bad "live ollama check"; fi
else
  if [ "${CTS_ALLOW_NO_OLLAMA:-}" = "1" ]; then
    echo "  ACCEPTED  ollama unreachable at $OLLAMA_URL, and CTS_ALLOW_NO_OLLAMA=1 was set."
    echo "            The model path ran only against recorded answers in section 4."
  else
    bad "ollama is unreachable at $OLLAMA_URL, so the live model path was never exercised (set CTS_ALLOW_NO_OLLAMA=1 to accept that)"
  fi
fi

echo
echo "11. sabotage: the checks above must be able to fail"
if out=$(python3 scripts/sabotage.py 2>&1); then
  printf '%s\n' "$out" | grep -E "^(--- attack|  PASS|  FAIL|  BROKEN|[0-9]+ attacks)"
  pass "every sabotage changed real output and every one was caught"
else
  printf '%s\n' "$out" | tail -30
  bad "a sabotage was not caught, or an attack was a no-op"
fi

echo
if [ "$fail" = 0 ]; then echo "VERIFY OK"; else echo "VERIFY FAILED"; fi
exit "$fail"
