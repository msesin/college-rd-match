"""Claude (Anthropic API): the one place that talks to the API.

One model for everything: Claude Haiku 5.5 (CLAUDE_MODEL in .env, default claude-haiku-5-5) at medium effort. It
evaluates students (ai_match_fit.py), reads transcripts (transcripts.py) and writes each college's
vibe (generate_college_answers). This project never uses another model or a higher effort. Key: CLAUDE_API_KEY.
"""

import json
import os
import re
import threading
import time
from collections import deque

MODEL_DEFAULT = "claude-haiku-5-5"

class RateLimiter:
    """At most `max_calls` calls in any `period` seconds, shared across threads."""

    def __init__(self, max_calls, period=60.0):
        self.max_calls, self.period = max_calls, period
        self.calls = deque()
        self.lock = threading.Lock()

    def wait(self):
        while True:
            with self.lock:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= self.period:
                    self.calls.popleft()
                if len(self.calls) < self.max_calls:
                    self.calls.append(now)
                    return
                sleep_for = self.period - (now - self.calls[0]) + 0.05
            time.sleep(sleep_for)


# ---------------------------------------------------------------- the API

def enabled():
    """True when .env has CLAUDE_API_KEY: otherwise the AI is off."""
    return bool(os.environ.get("CLAUDE_API_KEY"))


def model():
    return os.environ.get("CLAUDE_MODEL") or MODEL_DEFAULT


def make_client(timeout=300):
    import anthropic

    return anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"], timeout=timeout, max_retries=0)


PATIENT = 4   # retries (with backoff) when the API is busy, for batch commands and background runs
QUICK = 1     # while a student waits on the page: one retry, then give up


def strict(schema):
    """The schema as structured outputs take it: every object closed (additionalProperties false) and without the
    number bounds they do not support (the code checks those itself)."""
    if isinstance(schema, list):
        return [strict(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strict(v) for k, v in schema.items() if k not in ("minimum", "maximum")}
    if out.get("type") == "object":
        out["additionalProperties"] = False
    return out


class DemoNoAI(RuntimeError):
    """A request to the AI from a demo visitor's request (sources/demo_admin.py): refused."""


def call(client, model_name, content, schema, system=None, effort="medium", retries=PATIENT, max_tokens=16000,
         stream=False):
    """One request; the answer must fit the JSON schema. content: a prompt, or a list of content blocks (a file and
    a text); system: a text, or a list of blocks (with cache_control). stream=True for long answers (no HTTP
    timeout). Returns (parsed answer, usage, model that answered). Refused during a demo's request: the demos never
    ask the AI (decision 88), whatever page or bug would."""
    from sources import demo_admin

    if demo_admin.is_active():
        raise DemoNoAI("The demo never asks the AI.")
    kwargs = {"model": model_name, "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}],
              "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": strict(schema)}}}
    if system:
        kwargs["system"] = system
    client = client.with_options(max_retries=retries)
    started = time.monotonic()
    if stream:
        with client.messages.stream(**kwargs) as s:
            response = s.get_final_message()
    else:
        response = client.messages.create(**kwargs)
    if response.stop_reason == "refusal":
        raise RuntimeError(f"model declined ({getattr(response.stop_details, 'category', None)})")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("answer cut off (max_tokens)")
    text = next((b.text for b in response.content if b.type == "text"), "").strip()
    u = response.usage
    usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
             "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
             "seconds": round(time.monotonic() - started, 1)}
    return json.loads(text), usage, response.model


# Dollars per million input / output tokens (prompts up to 100K tokens); cache reads 0.1x input, cache writes 1.25x.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00)}   # Sonnet: one experiment, 2026-10-28


def cost(usage, model_name=None):
    """Rough cost in dollars of one request: Claude Haiku 5.5 unless model_name is another model in PRICES."""
    price_in, price_out = PRICES.get(model_name or MODEL_DEFAULT, PRICES[MODEL_DEFAULT])
    return (usage.get("input_tokens", 0) * price_in + usage.get("cache_read_input_tokens", 0) * price_in * 0.1
            + usage.get("cache_creation_input_tokens", 0) * price_in * 1.25
            + usage.get("output_tokens", 0) * price_out) / 1e6


def word_count(text):
    return len(re.findall(r"\b\w[\w'’-]*\b", text))
