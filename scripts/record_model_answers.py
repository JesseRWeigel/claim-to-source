#!/usr/bin/env python3
"""Record the local model's answers for every fixture claim into fixtures/llm-cache.

    python3 scripts/record_model_answers.py [--model NAME]

Run against a live ollama. The recorded answers let `--backend model` be replayed
offline, which is how the test suite exercises the model path without a green run
depending on a model being loaded.
"""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claim_to_source.article import load                      # noqa: E402
from claim_to_source.claims import extract                    # noqa: E402
from claim_to_source.evidence import profile_source           # noqa: E402
from claim_to_source.llm import (                             # noqa: E402
    DEFAULT_MODEL, ModelEmptyResponse, ModelUnavailable, OllamaClient,
)
from claim_to_source.sources import CachedSourceStore, RefusingFetcher  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--cache", default=str(ROOT / "fixtures" / "llm-cache"))
    a = ap.parse_args()

    store = CachedSourceStore(ROOT / "fixtures" / "cache" / "europepmc", RefusingFetcher())
    client = OllamaClient(model=a.model, cache_dir=a.cache, allow_network=True,
                          write_cache=True)
    done = failed = 0
    for path in sorted((ROOT / "fixtures" / "articles").glob("*.html")):
        art = load(path)
        for claim in extract(art):
            if claim.citation is None:
                continue
            res = store.lookup(claim.citation)
            if res.outcome != "found":
                continue
            source = profile_source(res.record).record.text
            try:
                out = client.judge(claim.text, source)
            except ModelEmptyResponse as exc:
                failed += 1
                print(f"  EMPTY  {path.name} {claim.id}: {exc}")
                continue
            except ModelUnavailable as exc:
                print(f"  UNAVAILABLE: {exc}")
                return 3
            done += 1
            print(f"  ok     {path.name} {claim.id}: {out['label']}")
    print(f"\n{done} recorded, {failed} unusable, "
          f"{client.stats.empty_responses} empty response(s), "
          f"{client.stats.retries} retr(ies), model {a.model}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
