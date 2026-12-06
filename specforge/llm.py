"""Thin Anthropic wrapper. Key comes from ANTHROPIC_API_KEY; every call is logged for the write-up."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_GROQ_MODEL = "groq/openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini/gemini-2.5-flash"
LITELLM_PREFIXES = ("groq/", "gemini/", "openai/", "openrouter/", "together_ai/", "mistral/")


def _resolve_backend(model: str | None) -> tuple[str, str]:
    """Choose ('anthropic'|'litellm', model_id) from explicit model, SPECFORGE_MODEL, and env keys."""
    m = model or os.environ.get("SPECFORGE_MODEL")
    has_anthropic = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    if m:
        if m.startswith(LITELLM_PREFIXES):
            return "litellm", m
        if not has_anthropic:
            if os.environ.get("GROQ_API_KEY"):
                return "litellm", m if m.startswith("groq/") else f"groq/{m}"
            if os.environ.get("GEMINI_API_KEY"):
                return "litellm", m if m.startswith("gemini/") else f"gemini/{m}"
        return "anthropic", m
    if has_anthropic:
        return "anthropic", DEFAULT_MODEL
    if os.environ.get("GROQ_API_KEY"):
        return "litellm", DEFAULT_GROQ_MODEL
    if os.environ.get("GEMINI_API_KEY"):
        return "litellm", DEFAULT_GEMINI_MODEL
    return "anthropic", DEFAULT_MODEL


def extract_json(text: str):
    """Parse the first JSON value in a model reply (tolerates ``` fences and chatter)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                continue
    if text.startswith("{") and text.rstrip().endswith("}"):
        try:
            return json.loads(f"[{text}]")
        except ValueError:
            pass
    raise ValueError("no JSON found in model reply")


class LLM:
    def __init__(self, model: str | None = None, log_path: str | Path | None = None):
        self.backend, self.model = _resolve_backend(model)
        if self.backend == "anthropic":
            import anthropic  # imported lazily so non-LLM commands work without the SDK
            self.client = anthropic.Anthropic()
        else:
            self.client = None
        self.log_path = Path(log_path) if log_path else None
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def _complete_litellm(self, system: str, user: str, max_tokens: int) -> str:
        import litellm

        litellm.suppress_debug_info = True
        kw = {"reasoning_effort": "low"} if "gpt-oss" in self.model else {}
        retryable = (litellm.RateLimitError, litellm.APIConnectionError,
                     litellm.InternalServerError, litellm.ServiceUnavailableError)
        for attempt in range(5):
            try:
                resp = litellm.completion(
                    model=self.model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    max_tokens=max_tokens,
                    **kw,
                )
                break
            except retryable as exc:
                msg = str(exc)
                if "Request too large" in msg or "tokens per day" in msg.lower() or attempt == 4:
                    raise
                m = re.search(r"try again in ([\d.]+)(ms|s)", msg, re.I)
                wait = (float(m.group(1)) / (1000 if m.group(2).lower() == "ms" else 1) + 1.0) if m else 0.0
                delay = max(wait, 15 * (attempt + 1)) if isinstance(exc, litellm.RateLimitError) else 5 * (attempt + 1)
                time.sleep(min(delay, 65.0))
        self.usage["calls"] += 1
        u = getattr(resp, "usage", None)
        if u:
            self.usage["input_tokens"] += getattr(u, "prompt_tokens", 0) or 0
            self.usage["output_tokens"] += getattr(u, "completion_tokens", 0) or 0
        text = resp.choices[0].message.content or ""
        if not text.strip():
            raise ValueError("model returned empty text")
        return text

    def complete(self, system: str, user: str, max_tokens: int = 8000, stage: str = "") -> str:
        if self.backend == "litellm":
            text = self._complete_litellm(system, user, max_tokens)
        else:
            import anthropic

            budget = max(max_tokens, 6000) if (os.environ.get("ANTHROPIC_BASE_URL") or not self.model.startswith("claude-")) else max_tokens
            text = ""
            for empty_try in range(3):
                for attempt in range(5):
                    try:
                        resp = self.client.messages.create(model=self.model, max_tokens=budget, system=system,
                                                           messages=[{"role": "user", "content": user}])
                        break
                    except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError):
                        if attempt == 4:
                            raise
                        time.sleep(5 * (attempt + 1))
                self.usage["calls"] += 1
                if resp.usage:
                    self.usage["input_tokens"] += resp.usage.input_tokens or 0
                    self.usage["output_tokens"] += resp.usage.output_tokens or 0
                text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
                if text.strip():
                    break
                budget = min(max(budget * 2, 12000), 16384)
            if not text.strip():
                raise ValueError("model returned empty text (exhausted max_tokens on thinking)")
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": time.time(), "stage": stage, "model": self.model,
                                     "system": system, "user": user, "reply": text}) + "\n")
        return text

    def json(self, system: str, user: str, stage: str = "", retries: int = 1, **kw):
        reply = self.complete(system + "\nReply with a single JSON value and nothing else.", user, stage=stage, **kw)
        for attempt in range(retries + 1):
            try:
                return extract_json(reply)
            except ValueError:
                if attempt == retries:
                    raise
                reply = self.complete(system, user + "\n\nYour previous reply was not valid JSON. "
                                      "Reply with only the JSON value.", stage=stage + ":retry", **kw)
