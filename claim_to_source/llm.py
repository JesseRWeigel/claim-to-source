"""Optional local model backend, talking to Ollama.

The one thing this file exists to get right: **an empty response is not an answer.**

Reasoning-capable models can spend the whole token budget thinking and return
``message.content == ""`` with ``done_reason == "length"``. A caller that treats that
string as a label silently scores every such claim as whatever the empty string maps to.
So ``OllamaClient.judge``:

* checks ``content.strip()`` before anything else,
* walks a retry ladder whose rungs change the thinking setting and the token budget,
* records every attempt's ``done_reason`` and eval counts,
* and raises ``ModelEmptyResponse`` if all attempts come back empty, which the caller
  turns into NOT CHECKED / MODEL_EMPTY_RESPONSE and prints. It is never a verdict.

Measured here, not assumed: with gemma4:26b-a4b-it-q4_K_M on ``/api/chat`` and
``num_predict`` 120, ``"think": "low"`` produced 398 characters of thinking, zero
characters of answer and ``done_reason`` "length". Omitting ``think`` behaved identically.
Only an explicit ``"think": false`` returned an answer, in 15 tokens. So the ladder starts
with thinking off and keeps a ``"low"`` rung at the end, where it exercises the gate rather
than the answer.

Responses are cached on disk by prompt hash so a run can be replayed without a model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

DEFAULT_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("CTS_MODEL", "gemma4:26b-a4b-it-q4_K_M")

SYSTEM = (
    "You compare one sentence from a health news article against the abstract of the "
    "study it cites. You answer only with a single JSON object and no other text."
)

TEMPLATE = """SOURCE (title and abstract of the cited study):
\"\"\"{source}\"\"\"

CLAIM (one sentence from the article):
\"\"\"{claim}\"\"\"

Reply with exactly this JSON and nothing else:
{{"label": "SUPPORTED" | "NOT_IN_SOURCE" | "UNCLEAR", "quote": "<verbatim sentence from the abstract, or empty string>"}}

Rules:
- SUPPORTED: the abstract states or directly implies the claim. "quote" must be copied
  word for word from the abstract above.
- NOT_IN_SOURCE: the abstract does not discuss the claim's subject at all. "quote" is "".
- UNCLEAR: anything else, including partial or ambiguous support. "quote" is "".
Do not explain. Output JSON only."""


class ModelEmptyResponse(RuntimeError):
    """Every attempt returned an empty message. Never scored as a label."""


class ModelUnavailable(RuntimeError):
    """The backend could not be reached, or the prompt was not in the replay cache."""


@dataclass
class Attempt:
    index: int
    done_reason: str
    content_chars: int
    think: Optional[str]
    num_predict: int
    eval_count: int = 0


@dataclass
class ModelStats:
    calls: int = 0
    cache_hits: int = 0
    empty_responses: int = 0
    retries: int = 0
    attempts: List[Attempt] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "calls": self.calls,
            "cache_hits": self.cache_hits,
            "empty_responses": self.empty_responses,
            "retries": self.retries,
            "attempts": [a.__dict__ for a in self.attempts],
        }


def extract_json(text: str) -> Optional[dict]:
    """Pull the first JSON object out of a model reply, fences and all."""
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    depth, start = 0, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(text[start:i + 1])
                start = None
    for c in candidates:
        try:
            obj = json.loads(c)
        except ValueError:
            continue
        if isinstance(obj, dict) and "label" in obj:
            return obj
    return None


class OllamaClient:
    """A thin, deliberately paranoid client."""

    # Attempt ladder. Each rung changes something that could plausibly cause an empty
    # reply. ``think`` is sent as-is when it is not None, so False means an explicit
    # "think": false and "low" means a small thinking budget.
    #
    # Measured on this box with gemma4:26b-a4b-it-q4_K_M, /api/chat, num_predict 120:
    #   "think": false  -> content 32 chars, eval_count 15,  done_reason "stop"
    #   "think": "low"  -> content 0 chars,  eval_count 120, done_reason "length",
    #                      398 characters of thinking and no answer at all
    #   think omitted   -> identical to "low"
    # So thinking off is the first rung, not the last. The "low" rung stays at the end
    # because other models answer fine with it, and because the gate below has to keep
    # working when a rung comes back empty.
    LADDER = ((False, 400), (False, 1200), ("low", 1200))

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        host: str = DEFAULT_HOST,
        cache_dir=None,
        allow_network: bool = True,
        timeout: float = 240.0,
        write_cache: bool = False,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.allow_network = allow_network
        self.timeout = timeout
        self.write_cache = write_cache
        self.stats = ModelStats()

    # -- cache
    def _key(self, claim: str, source: str) -> str:
        blob = f"{self.model}\x1f{claim.strip()}\x1f{source.strip()}"
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]

    def _cached(self, key: str) -> Optional[dict]:
        if not self.cache_dir:
            return None
        p = self.cache_dir / f"{key}.json"
        if not p.exists():
            return None
        with p.open(encoding="utf-8") as fh:
            return json.load(fh)

    def _store(self, key: str, payload: dict) -> None:
        if not self.cache_dir or not self.write_cache:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        p = self.cache_dir / f"{key}.json"
        with p.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1, sort_keys=True, ensure_ascii=False)
            fh.write("\n")

    # -- transport
    def _post(self, think: Optional[str], num_predict: int, claim: str, source: str) -> dict:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": TEMPLATE.format(source=source[:6000], claim=claim)},
            ],
            "stream": False,
            "options": {"temperature": 0, "num_predict": num_predict, "seed": 7},
        }
        if think is not None:
            body["think"] = think
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def judge(self, claim: str, source: str) -> dict:
        key = self._key(claim, source)
        hit = self._cached(key)
        if hit is not None:
            self.stats.cache_hits += 1
            return {"label": hit.get("label", "UNCLEAR"), "quote": hit.get("quote", "")}

        if not self.allow_network:
            raise ModelUnavailable(
                f"prompt {key} is not in the model cache and network use is disabled"
            )

        self.stats.calls += 1
        last_reasons = []
        for i, (think, num_predict) in enumerate(self.LADDER, start=1):
            if i > 1:
                self.stats.retries += 1
            try:
                data = self._post(think, num_predict, claim, source)
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
                raise ModelUnavailable(f"{self.host}: {type(exc).__name__}: {exc}") from exc

            content = (data.get("message", {}) or {}).get("content", "") or ""
            done_reason = str(data.get("done_reason", "") or "")
            self.stats.attempts.append(
                Attempt(
                    index=i,
                    done_reason=done_reason,
                    content_chars=len(content.strip()),
                    think=think,
                    num_predict=num_predict,
                    eval_count=int(data.get("eval_count", 0) or 0),
                )
            )
            if not content.strip():
                # This is the trap. An empty content with done_reason "length" means the
                # model spent its budget thinking. Counting it as an answer would score a
                # claim on nothing at all.
                self.stats.empty_responses += 1
                last_reasons.append(f"attempt {i}: empty, done_reason={done_reason!r}")
                continue

            obj = extract_json(content)
            if obj is None:
                last_reasons.append(f"attempt {i}: no JSON object in {len(content)} chars")
                continue
            payload = {
                "label": str(obj.get("label", "UNCLEAR")).upper().strip(),
                "quote": str(obj.get("quote", "") or ""),
                "model": self.model,
                "done_reason": done_reason,
                "attempt": i,
            }
            self._store(key, payload)
            return {"label": payload["label"], "quote": payload["quote"]}

        raise ModelEmptyResponse(
            f"{self.model} returned nothing usable in {len(self.LADDER)} attempts: "
            + "; ".join(last_reasons)
        )


def probe(host: str = DEFAULT_HOST, timeout: float = 8.0) -> List[str]:
    """Model names Ollama reports, or an empty list if it is not reachable."""
    try:
        req = urllib.request.Request(f"{host.rstrip('/')}/api/tags")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return []
