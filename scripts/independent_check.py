#!/usr/bin/env python3
"""An independent recount. Shares no code with the tool it checks.

    python3 scripts/independent_check.py            # checks every fixture article
    python3 scripts/independent_check.py --json out.json

This file deliberately imports nothing from ``claim_to_source``. It re-derives, from the
raw HTML fixtures and the raw Europe PMC cache JSON, with its own parser and its own
regexes:

  * how many claim-shaped sentences each article contains,
  * which study each cited link points at,
  * whether that study was done in animals, in cells, or in people,
  * the sample size, the ratio estimates and the absolute event rates in its abstract,
  * and the absolute-risk arithmetic, done again from first principles.

Then it compares those numbers against the tool's own ``--json`` output. A validator that
imports the code it validates inherits that code's bugs; this one cannot, because it has
never seen it. Where the two disagree, this script exits nonzero and prints both numbers.

The claim count is compared with a tolerance, because two independent sentence splitters
will not agree exactly and pretending otherwise would make this check a copy of the tool.
The numbers that matter, the arithmetic and the study facts, are compared exactly.
"""

import argparse
import html
import json
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
ARTICLES = ROOT / "fixtures" / "articles"
CACHE = ROOT / "fixtures" / "cache" / "europepmc"

problems = []
checks = 0


def ok(msg):
    global checks
    checks += 1
    print(f"  ok    {msg}")


def bad(msg):
    global checks
    checks += 1
    problems.append(msg)
    print(f"  FAIL  {msg}")


# --- our own, separate HTML handling ------------------------------------------------

def strip_tags(raw):
    raw = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>", " ", raw)
    raw = re.sub(r"(?i)</(p|div|li|h[1-6]|article|blockquote)>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]+>", "", raw))
    # Collapse the source file's own line wrapping, but keep block boundaries.
    return "\n".join(re.sub(r"[ \t\r\n]+", " ", block).strip()
                     for block in text.split("\n"))


def our_sentences(text):
    """Split on sentence punctuation followed by whitespace and a capital.

    No placeholder character is used to protect decimals: "9.361" is safe because the
    character after the dot is a digit, not whitespace. An earlier version substituted a
    control byte in and out again, which is the kind of thing that hides in a source file
    and makes a text scan skip it.
    """
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        for piece in re.split(r"(?<=[.!?])\s+(?=[\"'(]?[A-Z0-9])", line):
            piece = piece.strip()
            if piece:
                out.append(piece)
    return out


OUR_PREDICATE = re.compile(
    r"\b(caus\w*|prevent\w*|reduc\w*|lower\w*|boost\w*|improv\w*|increas\w*|rais\w*"
    r"|protect\w*|kill\w*|cut\w*|halv\w*|doubl\w*|tripl\w*|associated with|linked (to|with)"
    r"|correlated with)\b",
    re.I,
)
OUR_HEALTH = re.compile(
    r"\b(risk|cancer|heart|cardiovascular|stroke|mortality|death|dying|diabetes|blood "
    r"pressure|sleep|depression|dementia|survival|health|performance|microbiome|insulin"
    r"|muscle|cells?|sprint)\b",
    re.I,
)


def our_claim_count(raw_html):
    n = 0
    for s in our_sentences(strip_tags(raw_html)):
        if s.endswith("?") or len(s.split()) < 4:
            continue
        if OUR_PREDICATE.search(s) and OUR_HEALTH.search(s):
            n += 1
    return n


def our_links(raw_html):
    ids = []
    for m in re.finditer(r'href="([^"]+)"', raw_html):
        href = m.group(1)
        p = re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", href)
        if p:
            ids.append(("pmid", p.group(1)))
            continue
        d = re.search(r"doi\.org/(10\.[^\s\"]+)", href)
        if d:
            ids.append(("doi", d.group(1).rstrip(".")))
    return ids


# --- our own reading of the cached Europe PMC records --------------------------------

def load_cached(kind, value):
    slug = re.sub(r"[^a-z0-9]+", "-", f"{kind}:{value}".lower()).strip("-")
    path = CACHE / f"{slug}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("result")


def plain(record):
    """Strip markup without eating text.

    A naive ``<[^>]+>`` swallows everything between a bare "P<0.001" and the next real
    tag, which in the SPRINT abstract deleted the whole Results tail including the second
    hazard ratio. Only strings that look like actual tags are removed.
    """
    blob = (record.get("title") or "") + " " + (record.get("abstractText") or "")
    blob = re.sub(r"(?is)<h4>(.*?)</h4>", r" \1. ", blob)
    blob = re.sub(r"</?[a-zA-Z][a-zA-Z0-9]{0,9}\s*/?>", " ", blob)
    return html.unescape(blob)


ANIMAL = re.compile(r"\b(mice|mouse|murine|rats?|zebrafish|drosophila|c\. elegans|yeast)\b", re.I)
VITRO = re.compile(r"\b(in vitro|cell lines?|cultured|MDA-MB-\d+|BT-\d+|MCF-\d+)\b", re.I)
HUMAN = re.compile(r"\b(participants?|patients?|volunteers?|men|women|persons?|adults?|"
                   r"sprinters?|children)\b", re.I)


def our_species(record):
    text = plain(record)
    if HUMAN.search(text):
        return "human"
    if ANIMAL.search(text):
        return "animal"
    if VITRO.search(text):
        return "in_vitro"
    return "unknown"


def our_sample_size(record):
    """Largest count of people stated in the abstract, by our own reading."""
    text = plain(record)
    words = {"twelve": 12, "eleven": 11, "ten": 10, "twenty": 20, "fifty": 50}
    best = None
    for m in re.finditer(r"\b([\d][\d,]{0,11})\s+(?!person-years|patient-years)"
                         r"(?:\w+\s+){0,2}?(participants?|patients?|persons?|men|women|"
                         r"adults?|sprinters?|subjects?|volunteers?)\b", text, re.I):
        try:
            v = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        best = v if best is None else max(best, v)
    for word, v in words.items():
        if re.search(r"\b" + word + r"\s+(?:\w+\s+){0,2}?(male |female )?"
                     r"(participants?|patients?|sprinters?|adults?|men|women)\b", text, re.I):
            best = v if best is None else max(best, v)
    return best


def our_absolute_rates(record):
    """Pairs of percentages compared against one another, e.g. '1.65% per year vs. 2.19%'."""
    text = plain(record)
    out = []
    for m in re.finditer(r"([\d.]+)\s*%[^.;]{0,30}?(?:vs\.?|versus)\s*([\d.]+)\s*%", text, re.I):
        out.append((float(m.group(1)) / 100.0, float(m.group(2)) / 100.0))
    return out


def our_ratios(record):
    """Every number quoted in the run of text that follows a ratio label.

    Deliberately generous: it includes confidence limits, so it is a superset of what any
    reasonable extractor would report. The check is then "is the tool's set inside ours",
    which catches a tool reporting a ratio that is not in the abstract at all.
    """
    text = plain(record)
    out = set()
    for m in re.finditer(r"(?i)hazard ratios?|risk ratios?|odds ratios?|relative risks?", text):
        window = text[m.end(): m.end() + 600]
        stop = window.find(". ")
        if stop > 40:
            window = window[:stop]
        for nm in re.finditer(r"(?<![\d.])(\d\.\d{1,3})(?![\d])", window):
            v = float(nm.group(1))
            if 0.05 <= v <= 20:
                out.add(v)
    return out


# --- the comparison ------------------------------------------------------------------

def tool_json():
    files = sorted(str(p) for p in ARTICLES.glob("*.html"))
    proc = subprocess.run(
        [sys.executable, "-m", "claim_to_source", "--json", "--color", "never"] + files,
        cwd=ROOT, capture_output=True, text=True,
    )
    if proc.returncode == 3 or not proc.stdout.strip():
        print(proc.stderr[-2000:], file=sys.stderr)
        raise SystemExit("the tool did not produce JSON; nothing to check")
    return json.loads(proc.stdout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write our own derived numbers here")
    args = ap.parse_args()

    data = tool_json()
    derived = {}

    print("independent recount (this script shares no code with claim_to_source)")
    for report in data["reports"]:
        name = pathlib.Path(report["article"]["path"]).name
        raw = (ARTICLES / name).read_text(encoding="utf-8")

        # 1. claim count, within tolerance
        mine, theirs = our_claim_count(raw), report["summary"]["claims"]
        derived.setdefault(name, {})["claims"] = mine
        if abs(mine - theirs) <= 1:
            ok(f"{name}: {theirs} claims, independent count {mine}")
        else:
            bad(f"{name}: tool found {theirs} claims, independent count {mine}")

        # 2. the three buckets, recounted from the per-claim statuses.
        # Checking only that they sum correctly is not enough: a summary that moved every
        # NOT CHECKED claim into the NOT SUPPORTED bucket still sums correctly, and that
        # exact sabotage slipped past an earlier version of this script.
        s = report["summary"]
        tally = {"SUPPORTED": 0, "NOT SUPPORTED": 0, "NOT CHECKED": 0}
        for claim in report["claims"]:
            tally[claim["verdict"]["status"]] += 1
        want = {"supported": tally["SUPPORTED"], "not_supported": tally["NOT SUPPORTED"],
                "not_checked": tally["NOT CHECKED"], "claims": sum(tally.values())}
        got = {k: s[k] for k in want}
        if got == want:
            ok(f"{name}: the summary matches a recount of the claims ({want['claims']} claims)")
        else:
            bad(f"{name}: summary says {got}, recount of the claims says {want}")

        # 3. the links the tool says it followed are the links in the file
        mine_ids = {v for _, v in our_links(raw)}
        theirs_ids = {c["value"] for c in report["article"]["citations"]}
        if mine_ids == theirs_ids:
            ok(f"{name}: cited identifiers agree ({len(mine_ids)})")
        else:
            bad(f"{name}: citations differ, ours {sorted(mine_ids)} theirs {sorted(theirs_ids)}")

        # 4. per claim, re-derive the study facts and the arithmetic
        for claim in report["claims"]:
            src = claim.get("source")
            if not src or not src.get("pmid"):
                continue
            rec = load_cached("pmid", src["pmid"])
            if rec is None:
                for k, v in our_links(raw):
                    rec = rec or load_cached(k, v)
            if rec is None:
                bad(f"{name}: could not find a cached record for pmid {src['pmid']}")
                continue

            cid = claim["claim"]["id"]
            species = our_species(rec)
            tool_species = ("human" if src["human"] else
                            "animal" if src["animals"] else
                            "in_vitro" if src["in_vitro"] else "unknown")
            if species == tool_species:
                ok(f"{name}/{cid}: subjects agree ({species})")
            else:
                bad(f"{name}/{cid}: subjects differ, ours {species} theirs {tool_species}")

            n = our_sample_size(rec)
            if n == src["sample_size"]:
                ok(f"{name}/{cid}: sample size agrees ({n})")
            elif n is None or src["sample_size"] is None:
                bad(f"{name}/{cid}: sample size ours {n} theirs {src['sample_size']}")
            else:
                bad(f"{name}/{cid}: sample size ours {n} theirs {src['sample_size']}")

            mine_r = our_ratios(rec)
            theirs_r = {r["value"] for r in src["ratios"]}
            if theirs_r <= mine_r:
                ok(f"{name}/{cid}: every ratio the tool used appears in the abstract "
                   f"({sorted(theirs_r) or 'none'})")
            else:
                bad(f"{name}/{cid}: tool used ratios not found independently: "
                    f"{sorted(theirs_r - mine_r)}")

            # 5. the absolute-risk arithmetic, recomputed
            for f in claim["verdict"]["findings"]:
                if f["code"] != "MISSING_ABSOLUTE_RISK":
                    continue
                nums = f["numbers"]
                pairs = our_absolute_rates(rec)
                if not pairs:
                    bad(f"{name}/{cid}: tool computed an absolute risk but we find no "
                        f"event-rate pair in the abstract")
                    continue
                a, b = pairs[0]
                control = max(a, b) if nums["relative_factor"] < 1 else min(a, b)
                treated = min(a, b) if nums["relative_factor"] < 1 else max(a, b)
                want_baseline = round(control * 100, 4)
                want_projected = round(control * nums["relative_factor"] * 100, 4)
                want_source_diff = round(abs(a - b) * 100, 4)
                for key, want in (("baseline_pct", want_baseline),
                                  ("projected_pct", want_projected),
                                  ("source_difference_pp", want_source_diff),
                                  ("source_control_pct", round(control * 100, 4)),
                                  ("source_treated_pct", round(treated * 100, 4))):
                    got = round(float(nums[key]), 4)
                    if abs(got - want) < 1e-3:
                        ok(f"{name}/{cid}: {key} recomputed as {want}")
                    else:
                        bad(f"{name}/{cid}: {key} tool says {got}, we compute {want}")
                # and the derived reader-facing numbers
                want_diff = round((control * nums["relative_factor"] - control) * 100, 4)
                if abs(round(float(nums["difference_pp"]), 4) - want_diff) < 1e-3:
                    ok(f"{name}/{cid}: difference_pp recomputed as {want_diff}")
                else:
                    bad(f"{name}/{cid}: difference_pp tool says {nums['difference_pp']}, "
                        f"we compute {want_diff}")
                if want_diff:
                    want_nnt = round(1.0 / abs(want_diff / 100.0), 1)
                    if abs(float(nums["nnt"]) - want_nnt) <= 0.2:
                        ok(f"{name}/{cid}: nnt recomputed as {want_nnt}")
                    else:
                        bad(f"{name}/{cid}: nnt tool says {nums['nnt']}, we compute {want_nnt}")

    # 6. the corpus must not be uniform in either direction
    counts = {"SUPPORTED": 0, "NOT SUPPORTED": 0, "NOT CHECKED": 0}
    for report in data["reports"]:
        for claim in report["claims"]:
            counts[claim["verdict"]["status"]] += 1
    if all(v > 0 for v in counts.values()):
        ok(f"the corpus produces all three statuses: {counts}")
    else:
        bad(f"the corpus is one-sided: {counts}")

    # 7. no NOT CHECKED claim may carry an accusation or a nonzero confidence
    leaks = []
    for report in data["reports"]:
        for claim in report["claims"]:
            v = claim["verdict"]
            if v["status"] != "NOT CHECKED":
                continue
            if v["confidence"] != 0 or any(
                f["severity"] == "misrepresentation" for f in v["findings"]
            ):
                leaks.append(f"{report['article']['path']}:{claim['claim']['id']}")
    if leaks:
        bad(f"NOT CHECKED claims carrying an accusation: {leaks}")
    else:
        ok("no NOT CHECKED claim carries an accusation or a confidence score")

    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(derived, indent=2))

    print(f"\n{checks} independent checks, {len(problems)} disagreement(s)")
    for p in problems:
        print(f"  - {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
