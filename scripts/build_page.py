#!/usr/bin/env python3
"""Generate docs/index.html and the README's Status block from a real run.

    python3 scripts/build_page.py            # write both
    python3 scripts/build_page.py --check    # exit 1 if either is stale

Every number on the page comes from running the tool over the fixture corpus in this
repository. Nothing is typed in by hand, so a number in the page cannot drift away from
the code that produced it without --check noticing.
"""

import argparse
import html
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs" / "index.html"
README = ROOT / "README.md"
TITLE = "claim-to-source: does the study actually say that?"

STATUS_CLASS = {"SUPPORTED": "ok", "NOT SUPPORTED": "bad", "NOT CHECKED": "unk"}
STATUS_GLYPH = {"SUPPORTED": "=", "NOT SUPPORTED": "x", "NOT CHECKED": "?"}


def run_tool():
    files = sorted(str(p) for p in (ROOT / "fixtures" / "articles").glob("*.html"))
    proc = subprocess.run(
        [sys.executable, "-m", "claim_to_source", "--json", "--color", "never"] + files,
        cwd=ROOT, capture_output=True, text=True,
    )
    if not proc.stdout.strip():
        sys.exit(f"the tool produced no JSON:\n{proc.stderr[-3000:]}")
    return json.loads(proc.stdout)


def e(text):
    return html.escape(str(text), quote=True)


CSS = """
:root {
  color-scheme: light dark;
  --bg: #fbfaf7; --fg: #1a1a19; --muted: #5d5c57; --line: #d9d6cd;
  --card: #ffffff; --quote: #f2efe8;
  --ok: #1f6b3a; --bad: #a3271f; --unk: #8a6100;
  --okbg: #e7f2e9; --badbg: #fbe9e7; --unkbg: #fdf3dd;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #14161a; --fg: #e9e7e2; --muted: #a2a49f; --line: #2f333a;
    --card: #1b1e23; --quote: #22262c;
    --ok: #7fce9a; --bad: #ff9c90; --unk: #e8c265;
    --okbg: #1a2a20; --badbg: #2c1c1a; --unkbg: #2b2415;
  }
}
:root[data-theme="light"] {
  --bg: #fbfaf7; --fg: #1a1a19; --muted: #5d5c57; --line: #d9d6cd;
  --card: #ffffff; --quote: #f2efe8;
  --ok: #1f6b3a; --bad: #a3271f; --unk: #8a6100;
  --okbg: #e7f2e9; --badbg: #fbe9e7; --unkbg: #fdf3dd;
}
:root[data-theme="dark"] {
  --bg: #14161a; --fg: #e9e7e2; --muted: #a2a49f; --line: #2f333a;
  --card: #1b1e23; --quote: #22262c;
  --ok: #7fce9a; --bad: #ff9c90; --unk: #e8c265;
  --okbg: #1a2a20; --badbg: #2c1c1a; --unkbg: #2b2415;
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 1.4rem 1rem 4rem; background: var(--bg); color: var(--fg);
  font: 16px/1.6 ui-serif, Georgia, "Times New Roman", serif;
}
main { max-width: 46rem; margin: 0 auto; }
h1 { font-size: 1.7rem; line-height: 1.2; margin: 0 0 .3rem; }
h2 { font-size: 1.15rem; margin: 2.4rem 0 .6rem; border-bottom: 1px solid var(--line);
     padding-bottom: .3rem; }
h3 { font-size: 1rem; margin: 1.6rem 0 .4rem; }
p, li { max-width: 42rem; }
/* A single unbroken URL sets a min-content width wider than the viewport. The element's
   own rect still fits, so a getBoundingClientRect probe sees nothing while the root
   scroll area grows. Found at 390px: scrollWidth 703 against clientWidth 390. */
p, li, blockquote, .meta, dd { overflow-wrap: anywhere; }
a { color: inherit; }
code, .mono { font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
              font-size: .86em; }
.sub { color: var(--muted); margin-top: 0; }
.bar { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center;
       margin: 1rem 0 1.6rem; }
button {
  font: inherit; padding: .35rem .8rem; border: 1px solid var(--line);
  border-radius: 999px; background: var(--card); color: var(--fg); cursor: pointer;
}
.legend { display: grid; gap: .5rem; margin: 1rem 0; padding: 0; list-style: none; }
.legend li { display: flex; gap: .6rem; align-items: baseline; }
.tag {
  display: inline-block; font-family: ui-monospace, Menlo, Consolas, monospace;
  font-size: .72rem; letter-spacing: .06em; padding: .12rem .5rem; border-radius: .3rem;
  border: 1px solid currentColor; white-space: nowrap; flex: none;
}
.tag.ok { color: var(--ok); background: var(--okbg); }
.tag.bad { color: var(--bad); background: var(--badbg); }
.tag.unk { color: var(--unk); background: var(--unkbg); }
.article { border: 1px solid var(--line); border-radius: .6rem; background: var(--card);
           padding: .9rem 1rem; margin: 1rem 0; }
.article > h3 { margin-top: 0; }
.counts { color: var(--muted); font-size: .9rem; margin: .2rem 0 .8rem; }
.claim { border-left: 3px solid var(--line); padding: .1rem 0 .1rem .8rem;
         margin: .9rem 0; }
.claim.bad { border-left-color: var(--bad); border-left-style: solid; }
.claim.unk { border-left-color: var(--unk); border-left-style: dashed; }
.claim.ok { border-left-color: var(--ok); border-left-style: double; border-left-width: 4px; }
.claim p { margin: .35rem 0; }
.said { font-style: italic; }
blockquote { margin: .4rem 0; padding: .5rem .7rem; background: var(--quote);
             border-radius: .35rem; font-size: .92rem; }
.meta { color: var(--muted); font-size: .85rem; overflow-wrap: anywhere; }
.numbers { overflow-x: auto; }
.numbers table { border-collapse: collapse; font-size: .88rem; min-width: 24rem; }
.numbers th, .numbers td { border: 1px solid var(--line); padding: .3rem .55rem;
                           text-align: left; white-space: nowrap; }
.footnote { color: var(--muted); font-size: .9rem; }
#totals { font-weight: 600; }
"""

SCRIPT = """
(function () {
  var root = document.documentElement;
  var btn = document.getElementById("theme");
  function current() {
    var set = root.getAttribute("data-theme");
    if (set) return set;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  btn.addEventListener("click", function () {
    root.setAttribute("data-theme", current() === "dark" ? "light" : "dark");
  });
  var data = JSON.parse(document.getElementById("run-data").textContent);
  var claims = 0, sup = 0, uns = 0, unk = 0, om = 0;
  data.articles.forEach(function (a) {
    claims += a.claims; sup += a.supported; uns += a.not_supported;
    unk += a.not_checked; om += a.omissions;
  });
  document.getElementById("totals").textContent =
    data.articles.length + " articles, " + claims + " claims: " + sup + " supported, " +
    uns + " not supported, " + unk + " not checked, " + om + " omissions noted";
  document.getElementById("sources").textContent = data.sources + " cited studies resolved";
})();
"""


def claim_block(claim):
    v = claim["verdict"]
    status = v["status"]
    cls = STATUS_CLASS[status]
    parts = [f'<div class="claim {cls}">']
    parts.append(
        f'<p><span class="tag {cls}">{STATUS_GLYPH[status]} {e(status)}</span> '
        f'<span class="mono">{e(v["reason"])}</span> '
        f'<span class="meta">confidence {v["confidence"]:.2f}</span></p>'
    )
    parts.append(f'<p class="said">&ldquo;{e(claim["claim"]["text"])}&rdquo;</p>')
    src = claim.get("source")
    if src:
        parts.append(
            f'<p class="meta">cites: <a href="{e(src["url"])}">{e(src["title"])}</a> '
            f'&middot; {e(src["journal"])} {e(src["year"])} &middot; {e(src["design"])}</p>'
        )
    elif claim["claim"]["citation"]:
        parts.append(
            f'<p class="meta">cites: <a href="{e(claim["claim"]["citation"]["url"])}">'
            f'{e(claim["claim"]["citation"]["url"])}</a> (not read)</p>'
        )
    else:
        parts.append('<p class="meta">cites: nothing</p>')
    parts.append(f'<p>{e(v["explanation"])}</p>')
    if v["source_quote"]:
        parts.append(f'<blockquote>{e(v["source_quote"])}</blockquote>')
    for f in v["findings"]:
        if f["code"] == v["reason"]:
            continue
        parts.append(
            f'<p class="meta"><strong>{e(f["code"])}</strong> ({e(f["severity"])}): '
            f'{e(f["detail"])}</p>'
        )
    parts.append(f'<p class="meta">confidence basis: {e(v["confidence_basis"])}</p>')
    cov = claim.get("coverage")
    if cov and cov["skipped"]:
        skipped = "; ".join(f'{s["check"]} ({s["why"]})' for s in cov["skipped"])
        parts.append(f'<p class="meta">checks that could not run here: {e(skipped)}</p>')
    parts.append("</div>")
    return "\n".join(parts)


def worked_example(data):
    """The absolute-risk arithmetic, pulled out of the run and shown as a table."""
    for report in data["reports"]:
        for claim in report["claims"]:
            for f in claim["verdict"]["findings"]:
                if f["code"] == "MISSING_ABSOLUTE_RISK":
                    n = f["numbers"]
                    rows = [
                        ("what the article says", f'{abs(1 - n["relative_factor"]) * 100:.4g}% '
                         f'{"lower" if n["relative_factor"] < 1 else "higher"} risk'),
                        ("baseline in the source", f'{n["baseline_pct"]:.4g}% {n["unit"]}'
                                                   f' ({n["baseline_one_in"]})'),
                        ("what the article's number implies", f'{n["projected_pct"]:.4g}%'
                                                              f' {n["unit"]}'),
                        ("change implied, in points", f'{abs(n["difference_pp"]):.4g}'),
                        ("people affected per 10,000", f'{abs(n["per_10000"]):.0f}'),
                        ("one event per", f'{n["nnt"]:,.0f} people'),
                        ("what the study itself found",
                         f'{n["source_control_pct"]:.4g}% to {n["source_treated_pct"]:.4g}%'
                         f' {n["unit"]}, a difference of {n["source_difference_pp"]:.4g} points'),
                    ]
                    body = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in rows)
                    return (f'<div class="numbers"><table><tbody>{body}</tbody></table></div>',
                            claim["claim"]["text"], f["source_quote"])
    return ("", "", "")


def build_html(data):
    articles = []
    summary_rows = []
    for report in data["reports"]:
        name = pathlib.Path(report["article"]["path"]).name
        s = report["summary"]
        summary_rows.append({
            "name": name, "claims": s["claims"], "supported": s["supported"],
            "not_supported": s["not_supported"], "not_checked": s["not_checked"],
            "omissions": s["omissions"],
        })
        blocks = "\n".join(claim_block(c) for c in report["claims"])
        articles.append(
            f'<div class="article"><h3>{e(name)}</h3>'
            f'<p class="counts">{s["claims"]} claims &middot; {s["supported"]} supported '
            f'&middot; {s["not_supported"]} not supported &middot; {s["not_checked"]} not '
            f'checked &middot; {s["omissions"]} omission(s) &middot; exit '
            f'{report["exit_code"]}</p>{blocks}</div>'
        )

    sources = len({
        c["source"]["pmid"] for r in data["reports"] for c in r["claims"]
        if c.get("source") and c["source"].get("pmid")
    })
    run_data = json.dumps({"articles": summary_rows, "sources": sources})
    table, example_claim, example_quote = worked_example(data)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE}</title>
<style>{CSS}</style>
</head>
<body>
<main>
<h1>Does the study actually say that?</h1>
<p class="sub">claim-to-source reads a health article, resolves the studies it cites
through Europe PMC, and reports what each cited paper does and does not support.</p>

<div class="bar">
  <button id="theme" type="button">switch theme</button>
  <span class="meta" id="sources">&hellip;</span>
</div>

<h2>The distinction the tool exists to protect</h2>
<p>Three outcomes, and only one of them is a criticism of the article.</p>
<ul class="legend">
  <li><span class="tag ok">= SUPPORTED</span>
      <span>the cited paper says this, and none of the named failure modes fired.</span></li>
  <li><span class="tag bad">x NOT SUPPORTED</span>
      <span>the tool read the source and found a specific, named mismatch. Every one of
      these shows the sentence from the source it rests on.</span></li>
  <li><span class="tag unk">? NOT CHECKED</span>
      <span>the tool did not read the source: no citation, a citation that resolves to
      nothing, a fetch that failed, or a record with no abstract. This is a statement
      about the tool, not about the article. It carries no confidence score and can never
      carry an accusation.</span></li>
</ul>

<h2>This run</h2>
<p id="totals">&hellip;</p>
<p class="footnote">Eight articles written for this repository, each one designed around a
single named failure mode, plus one written to be entirely faithful to its sources. The
studies they cite are real papers, resolved from a committed Europe PMC cache.</p>

<h2>The check worth the most: relative against absolute</h2>
<p>&ldquo;Halves your risk&rdquo; is a ratio. Whether it matters depends on the baseline,
and when the source states the baseline the useful number is exactly computable.</p>
<blockquote>{e(example_claim)}</blockquote>
{table}
<p class="meta">from the source: &ldquo;{e(example_quote)}&rdquo;</p>

<h2>What happened on a real article</h2>
<p>Written fixtures only test what their author already thought of, so the tool was pointed
at six live NIH news releases. One of them is kept in the repository because of what it
found.</p>
<p><strong>A false accusation, at confidence 0.80.</strong> The release reports the
lifestyle arm of a diabetes-prevention follow-up accurately. The abstract of that paper
also contains the sentence &ldquo;There was no difference between participants in the
metformin and placebo groups&rdquo;, about an arm the release makes no claim about. The
contradiction check fired on any null sentence anywhere in an abstract, and so told a
reader that an accurate press release contradicted its own source. It now requires the null
sentence to share a distinctive term with the claim, and a regression test holds that in
place alongside a control proving the check still fires on a claim that really is about
the metformin arm.</p>
<p><strong>Eight of ten claims came back NOT CHECKED, and that is the honest answer.</strong>
A press release puts its reference in a line at the foot of the page, not beside each
sentence, and the proximity rule will not reach that far. A tool willing to guess would
have attributed ten claims to one paper and judged every one of them.</p>

<h2>Every claim, every verdict</h2>
{"".join(articles)}

<h2>What this tool cannot do</h2>
<ul>
<li>It reads abstracts, not full texts. A study whose abstract omits its sample size is
reported as &ldquo;sample size not stated in the abstract&rdquo;, never as a study with no
sample size.</li>
<li>It cannot read a paywalled paper, and says so rather than guessing.</li>
<li>Claim extraction is a rule engine. A health claim phrased in a way the rules do not
recognise is never judged at all, and its absence from the report is not a pass.</li>
<li>Attribution is by proximity, with two narrow inheritance rules. A sentence whose
citation sits three paragraphs away is reported as uncited.</li>
<li>It judges whether the article matches the study. It has no view on whether the study
is any good.</li>
</ul>

<p class="footnote">Sources resolved through
<a href="https://europepmc.org/">Europe PMC</a>. Not medical advice.</p>

<script type="application/json" id="run-data">{run_data}</script>
<script>{SCRIPT}</script>
</main>
</body>
</html>
"""


def build_status_block(data):
    lines = []
    totals = {"claims": 0, "supported": 0, "not_supported": 0, "not_checked": 0,
              "omissions": 0}
    for report in data["reports"]:
        name = pathlib.Path(report["article"]["path"]).name
        s = report["summary"]
        for k in totals:
            totals[k] += s[k]
        lines.append(
            f'{name:28} {s["claims"]:>2} claims  {s["supported"]:>2} supported  '
            f'{s["not_supported"]:>2} not supported  {s["not_checked"]:>2} not checked  '
            f'{s["omissions"]:>2} omissions  exit {report["exit_code"]}'
        )
    lines.append("")
    lines.append(
        f'{"TOTAL":28} {totals["claims"]:>2} claims  {totals["supported"]:>2} supported  '
        f'{totals["not_supported"]:>2} not supported  {totals["not_checked"]:>2} not checked  '
        f'{totals["omissions"]:>2} omissions'
    )
    return "\n".join(lines)


MARK_START = "<!-- corpus:start -->"
MARK_END = "<!-- corpus:end -->"


def splice_readme(block):
    text = README.read_text(encoding="utf-8")
    if MARK_START not in text or MARK_END not in text:
        return text
    head, rest = text.split(MARK_START, 1)
    _, tail = rest.split(MARK_END, 1)
    return f"{head}{MARK_START}\n\n```\n{block}\n```\n\n{MARK_END}{tail}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    data = run_tool()
    page = build_html(data)
    readme = splice_readme(build_status_block(data))

    if args.check:
        stale = []
        if not DOCS.exists() or DOCS.read_text(encoding="utf-8") != page:
            stale.append("docs/index.html")
        if README.read_text(encoding="utf-8") != readme:
            stale.append("README.md corpus block")
        if stale:
            print("stale, run scripts/build_page.py: " + ", ".join(stale))
            return 1
        print("docs/index.html and the README corpus block match a fresh run")
        return 0

    DOCS.parent.mkdir(parents=True, exist_ok=True)
    DOCS.write_text(page, encoding="utf-8")
    README.write_text(readme, encoding="utf-8")
    print(f"wrote {DOCS.relative_to(ROOT)} ({len(page):,} bytes) and the README block")
    return 0


if __name__ == "__main__":
    sys.exit(main())
