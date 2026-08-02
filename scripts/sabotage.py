#!/usr/bin/env python3
"""Break the implementation on purpose and require the checks to notice.

    python3 scripts/sabotage.py            # all attacks
    python3 scripts/sabotage.py --list

Each attack works on a throwaway copy of the tree, never on the working tree.

The order of operations matters more than the attacks themselves. An attack that turns out
to be a no-op looks exactly like a hole in the verification, and acting on that reading
means weakening a check that was already fine. So every attack must first PROVE it changed
real output: the probe command is run before and after the patch and the two outputs are
compared. Only if the output genuinely moved does the attack go on to demand that the
checks fail. An attack whose probe output is unchanged is reported as a broken attack, not
as a gap.
"""

import argparse
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent

CLI = [sys.executable, "-m", "claim_to_source", "--color", "never"]
FIXTURE = "fixtures/articles/{}"

# Each attack: a one-line patch, a probe whose output must change, and a check that must
# then fail. "expect" describes, in advance, how the probe output is supposed to move.
ATTACKS = [
    {
        "name": "species detector always returns nothing",
        "file": "claim_to_source/detect.py",
        "old": '    """Animal study reported as a human result."""\n    if not profile.is_animal_only:',
        "new": '    """Animal study reported as a human result."""\n    return None\n    if not profile.is_animal_only:',
        "probe": CLI + [FIXTURE.format("mouse-as-human.html")],
        "expect": "the mouse article stops being flagged SPECIES_MISMATCH",
        "must_vanish": "SPECIES_MISMATCH",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_fixtures", "-q"],
        ],
    },
    {
        "name": "NOT CHECKED counted as NOT SUPPORTED",
        "file": "claim_to_source/verdict.py",
        "old": "        for v in vs:\n            counts[v.status] += 1",
        "new": ("        for v in vs:\n"
                "            counts[Status.NOT_SUPPORTED if v.status is Status.NOT_CHECKED "
                "else v.status] += 1"),
        "probe": CLI + [FIXTURE.format("unchecked.html")],
        "expect": "the four unchecked claims are counted as unsupported",
        "must_appear": "4 not supported",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_verdict", "tests.test_fixtures", "-q"],
            [sys.executable, "scripts/independent_check.py"],
        ],
    },
    {
        "name": "absolute risk arithmetic drops the multiplication",
        "file": "claim_to_source/numbers.py",
        "old": "    projected = baseline * factor",
        "new": "    projected = baseline",
        "probe": CLI + [FIXTURE.format("relative-risk.html")],
        "expect": "the projected absolute risk equals the baseline, so the change is zero",
        "must_vanish": "1.095% per year",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_numbers", "tests.test_fixtures", "-q"],
            [sys.executable, "scripts/independent_check.py"],
        ],
    },
    {
        "name": "support check accuses every claim of not being in its source",
        "file": "claim_to_source/entail.py",
        "old": "def lexical_entailment(claim_text: str, source_text: str) -> Entailment:\n    anchors",
        "new": ('def lexical_entailment(claim_text: str, source_text: str) -> Entailment:\n'
                '    return Entailment("NOT_IN_SOURCE", "", "sabotage", "lexical", 0.0)\n'
                '    anchors'),
        "probe": CLI + [FIXTURE.format("well-sourced.html")],
        "expect": "the faithful control article is called unsupported four times over",
        "must_appear": "4 not supported",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_fixtures", "-q"],
            [sys.executable, "scripts/independent_check.py"],
        ],
    },
    {
        "name": "a failed fetch is reported as a source that does not exist",
        "file": "claim_to_source/sources.py",
        "old": '                return Resolution("fetch_failed", citation, error=f"{type(exc).__name__}: {exc}")',
        "new": '                return Resolution("not_found", citation, error=f"{type(exc).__name__}: {exc}")',
        "probe": CLI + [FIXTURE.format("unchecked.html")],
        "expect": "FETCH_FAILED collapses into SOURCE_NOT_FOUND",
        "must_vanish": "FETCH_FAILED",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_sources", "tests.test_fixtures", "-q"],
        ],
    },
    {
        "name": "Verdict gets a truth value again",
        "file": "claim_to_source/verdict.py",
        "old": "    def __bool__(self):  # pragma: no cover - the raise is the behaviour under test\n        raise TypeError(",
        "new": "    def __bool__(self):  # pragma: no cover - the raise is the behaviour under test\n        return True\n        raise TypeError(",
        "probe": [sys.executable, "-c",
                  "import sys; sys.path.insert(0,'.');"
                  "from claim_to_source.verdict import Verdict, Status;"
                  "v=Verdict(Status.NOT_CHECKED,'FETCH_FAILED','x',0.0,'b');"
                  "print('truthy' if v else 'falsy')"],
        "expect": "`if verdict:` silently succeeds instead of raising",
        "must_appear": "truthy",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_verdict", "-q"],
        ],
    },
    {
        "name": "the contradiction detector stops requiring topical overlap",
        "file": "claim_to_source/detect.py",
        "old": "    if not best_shared:\n        return None",
        "new": "    if not best_shared:\n        best_quote = profile.null_quotes[0]",
        "probe": CLI + ["fixtures/real/nih-prediabetes-multimorbidity.html"],
        "expect": "a faithful NIH press release is accused of contradicting its own source",
        "must_appear": "DIRECTION_CONTRADICTED",
        "checks": [
            [sys.executable, "-m", "unittest", "tests.test_real_article", "-q"],
        ],
    },
    {
        "name": "the page stops regenerating from a real run",
        "file": "scripts/build_page.py",
        "old": '    parts.append(f\'<p>{e(v["explanation"])}</p>\')',
        "new": "    parts.append('<p>TODO: explain this verdict</p>')",
        "probe": [sys.executable, "scripts/build_page.py", "--check"],
        "expect": "the committed page no longer matches a fresh build",
        "must_appear": "stale",
        "checks": [
            [sys.executable, "scripts/build_page.py", "--check"],
        ],
    },
]


def run(cmd, cwd):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=600)
    return p.returncode, (p.stdout + p.stderr)


def normalise(text, cwd):
    """Strip the temp path so before/after outputs are comparable."""
    return text.replace(str(cwd), "").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--only", type=int, help="run one attack by index")
    args = ap.parse_args()

    if args.list:
        for i, a in enumerate(ATTACKS):
            print(f"{i}. {a['name']}")
        return 0

    attacks = [ATTACKS[args.only]] if args.only is not None else ATTACKS
    failures = []

    for i, attack in enumerate(attacks):
        print(f"\n--- attack: {attack['name']}")
        with tempfile.TemporaryDirectory(prefix="cts-sabotage-") as tmp:
            work = pathlib.Path(tmp) / "repo"
            shutil.copytree(
                ROOT, work,
                ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".venv"),
            )
            target = work / attack["file"]
            source = target.read_text(encoding="utf-8")
            if attack["old"] not in source:
                failures.append(f"{attack['name']}: the patch anchor no longer exists in "
                                f"{attack['file']}, so this attack patches nothing")
                print("  BROKEN ATTACK  anchor text not found; this proves nothing")
                continue

            before_code, before_out = run(attack["probe"], work)
            target.write_text(source.replace(attack["old"], attack["new"], 1),
                              encoding="utf-8")
            # A patch that leaves the file byte-identical is a no-op with a confident name.
            if target.read_text(encoding="utf-8") == source:
                failures.append(f"{attack['name']}: the patch did not change the file")
                print("  BROKEN ATTACK  the file is unchanged")
                continue
            after_code, after_out = run(attack["probe"], work)

            b, a = normalise(before_out, work), normalise(after_out, work)
            if b == a and before_code == after_code:
                failures.append(
                    f"{attack['name']}: the probe output is identical before and after, so "
                    f"the attack is a no-op. Fix the attack before concluding anything "
                    f"about the checks."
                )
                print("  BROKEN ATTACK  probe output did not move; nothing was proved")
                continue

            print(f"  output moved: {attack['expect']}")
            print(f"    exit {before_code} -> {after_code}, "
                  f"{len(b)} -> {len(a)} chars of output")
            if "must_vanish" in attack:
                if attack["must_vanish"] in b and attack["must_vanish"] not in a:
                    print(f"    '{attack['must_vanish']}' was present and is now gone")
                else:
                    failures.append(
                        f"{attack['name']}: expected {attack['must_vanish']!r} to disappear "
                        f"from the probe output and it did not")
                    print(f"  BROKEN ATTACK  {attack['must_vanish']!r} did not disappear")
                    continue
            if "must_appear" in attack:
                if attack["must_appear"] not in b and attack["must_appear"] in a:
                    print(f"    '{attack['must_appear']}' was absent and is now present")
                else:
                    failures.append(
                        f"{attack['name']}: expected {attack['must_appear']!r} to appear in "
                        f"the probe output and it did not")
                    print(f"  BROKEN ATTACK  {attack['must_appear']!r} did not appear")
                    continue

            noticed = False
            for check in attack["checks"]:
                code, out = run(check, work)
                label = " ".join(str(c) for c in check[-3:])
                if code != 0:
                    noticed = True
                    first = next((ln for ln in out.splitlines()
                                  if "FAIL" in ln or "Error" in ln or "stale" in ln), "")
                    print(f"    caught by `{label}` (exit {code}) {first[:100]}")
                else:
                    print(f"    NOT caught by `{label}` (exit 0)")
            if noticed:
                print("  PASS  the sabotage was caught")
            else:
                failures.append(f"{attack['name']}: no check noticed this")
                print("  FAIL  nothing noticed this sabotage")

    print(f"\n{len(attacks)} attacks, {len(failures)} problem(s)")
    for f in failures:
        print(f"  - {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
