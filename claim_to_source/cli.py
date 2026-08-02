"""Command line entry point.

    python3 -m claim_to_source fixtures/articles/*.html
    python3 -m claim_to_source --json --backend model article.html
    python3 -m claim_to_source --url https://example.org/story   # needs --network

Exit codes are meaningful and are documented in verdict.py:

    0  every claim supported, nothing omitted
    1  at least one claim NOT SUPPORTED
    2  nothing unsupported, but at least one claim could not be checked
    3  the tool itself failed
    4  nothing unsupported or unchecked, but context was omitted

Network use is off by default. With ``--offline`` (the default) a source that is not in
the cache is reported as FETCH_FAILED rather than fetched, which is the honest outcome:
the tool did not read it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, article as article_mod
from .check import check_article
from .entail import lexical_entailment, model_entailment
from .report import render, render_json
from .sources import CachedSourceStore, HttpFetcher, RefusingFetcher
from .verdict import EXIT_TOOL_ERROR

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "fixtures" / "cache" / "europepmc"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="claim-to-source",
        description="Check a health article's claims against the studies it cites.",
    )
    p.add_argument("paths", nargs="*", help="article files (.html or .txt)")
    p.add_argument("--url", action="append", default=[],
                   help="fetch an article URL (implies --network)")
    p.add_argument("--cache-dir", default=str(DEFAULT_CACHE))
    p.add_argument("--network", action="store_true",
                   help="allow Europe PMC lookups for sources not in the cache")
    p.add_argument("--write-cache", action="store_true",
                   help="save newly fetched source records into the cache")
    p.add_argument("--backend", choices=("lexical", "model"), default="lexical",
                   help="how the support check is decided (default: lexical, deterministic)")
    p.add_argument("--model", default=None, help="ollama model name for --backend model")
    p.add_argument("--ollama-host", default=None)
    p.add_argument("--model-cache", default=None,
                   help="directory of recorded model answers, for reproducible runs")
    p.add_argument("--model-network", action="store_true",
                   help="allow live calls to ollama (otherwise only the recorded cache)")
    p.add_argument("--write-model-cache", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quiet", action="store_true", help="hide supported claims")
    p.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    p.add_argument("--version", action="version", version=f"claim-to-source {__version__}")
    return p


def _load_url(url: str):
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": f"claim-to-source/{__version__}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return article_mod.parse_html(raw, url)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not args.paths and not args.url:
        print("nothing to check: give one or more article files, or --url", file=sys.stderr)
        return EXIT_TOOL_ERROR

    fetcher = HttpFetcher() if args.network else RefusingFetcher(
        "source lookups are offline (pass --network to allow them)"
    )
    store = CachedSourceStore(args.cache_dir, fetcher, write=args.write_cache)

    entailer = lexical_entailment
    client = None
    if args.backend == "model":
        from .llm import DEFAULT_HOST, DEFAULT_MODEL, OllamaClient

        client = OllamaClient(
            model=args.model or DEFAULT_MODEL,
            host=args.ollama_host or DEFAULT_HOST,
            cache_dir=args.model_cache,
            allow_network=args.model_network,
            write_cache=args.write_model_cache,
        )
        entailer = lambda c, s: model_entailment(c, s, client)  # noqa: E731

    articles = []
    try:
        for path in args.paths:
            articles.append(article_mod.load(path))
        for url in args.url:
            articles.append(_load_url(url))
    except OSError as exc:
        print(f"could not read article: {exc}", file=sys.stderr)
        return EXIT_TOOL_ERROR

    reports = [check_article(a, store, entailer, args.backend) for a in articles]

    colour = args.color == "always" or (args.color == "auto" and sys.stdout.isatty())
    if args.json:
        extra = {"model_stats": client.stats.to_dict()} if client else {}
        print(render_json(reports, extra))
    else:
        for r in reports:
            print(render(r, colour=colour, quiet=args.quiet))
            print()
        if client and client.stats.empty_responses:
            # Loud, because an empty model response is the failure mode most likely to be
            # mistaken for an answer.
            print(
                f"warning: the model returned an empty response "
                f"{client.stats.empty_responses} time(s); those claims are NOT CHECKED, "
                f"not unsupported",
                file=sys.stderr,
            )

    return max(r.exit_code for r in reports)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
