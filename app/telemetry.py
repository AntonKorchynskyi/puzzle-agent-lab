"""Call records for the run timeline: what was called, how long it took, and what it cost.

Every model, embedding, tool, delegation and graph-node call becomes a record with a unique
``call_id``. Records may also be nested inside other events, for example the reviewer's calls
inside its A2A artifact. ``summarize`` counts each call ID once wherever it appears.

Billed calls carry the provider's reported token usage and the rate snapshot used to estimate
their cost. A billed call without usage or without a known rate makes the estimate incomplete.
Records never contain prompts, headers or credentials.
"""

import json
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

RATES = json.loads((Path(__file__).parent / "rates.json").read_text(encoding="utf-8"))
SNAPSHOT_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def rate_for(model: str) -> dict | None:
    """The rate snapshot for a model. Dated model snapshots share their family's rate."""
    rate = RATES["models"].get(model) or RATES["models"].get(SNAPSHOT_SUFFIX.sub("", model or ""))
    return {**rate, "as_of": RATES["as_of"], "unit": "USD per 1M tokens"} if rate else None


def estimate(model: str, usage: dict | None) -> dict:
    """Estimated cost of one billed call, labelled incomplete when usage or the rate is missing."""
    rate = rate_for(model)
    if not usage or not rate or usage.get("input_tokens") is None:
        missing = "usage" if not usage or usage.get("input_tokens") is None else "rate"
        return {"usd": None, "complete": False, "missing": missing, "rates": rate}
    cached = usage.get("cached_input_tokens") or 0
    usd = ((usage["input_tokens"] - cached) * rate["input"] + cached * rate["cached_input"]
           + (usage.get("output_tokens") or 0) * rate["output"]) / 1_000_000
    return {"usd": round(usd, 8), "complete": True, "rates": rate}


def chat_usage(message) -> dict | None:
    """Token usage reported on a LangChain AIMessage, in the lab's field names."""
    usage = getattr(message, "usage_metadata", None)
    if not usage:
        return None
    details = usage.get("input_token_details") or {}
    output = usage.get("output_token_details") or {}
    return {key: value for key, value in {
        "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
        "cached_input_tokens": details.get("cache_read"), "reasoning_tokens": output.get("reasoning"),
    }.items() if value is not None}


def record(kind: str, name: str, *, started: float, started_at: str, billed: bool = False, model: str | None = None,
           usage: dict | None = None, error: BaseException | None = None, **details) -> dict:
    call = {"call_id": details.pop("call_id", None) or uuid4().hex, "kind": kind, "name": name,
            "started_at": started_at, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "billed": billed, **details}
    if billed:
        call.update(model=model, usage=usage, cost=estimate(model, usage))
    if error is not None:
        # Provider messages may echo credentials or request headers. Keep the category only.
        call["error"] = type(error).__name__
    return call


@contextmanager
def timed(kind: str, name: str, sink, **details):
    """Time a block and pass its call record to ``sink``. The block may add fields to the yielded dict."""
    started, started_at, extra = time.perf_counter(), now(), {}
    try:
        yield extra
    except BaseException as error:
        sink(record(kind, name, started=started, started_at=started_at, error=error,
                    **{**details, **extra, "status": "error"}))
        raise
    sink(record(kind, name, started=started, started_at=started_at, **details, **extra))


def calls_in(events: list[dict]):
    """Every call record in the events, including nested ``calls`` lists."""
    for event in events:
        if "call_id" in event and "kind" in event:
            yield event
        for nested in event.get("calls") or []:
            yield from calls_in([nested])


def summarize(events: list[dict]) -> dict:
    """Totals for a run. Each call ID counts once, however many events mention it."""
    unique = {}
    for call in calls_in(events):
        unique.setdefault(call["call_id"], call)
    counts, input_tokens, output_tokens, usd, incomplete = {}, 0, 0, 0.0, 0
    for call in unique.values():
        counts[call["kind"]] = counts.get(call["kind"], 0) + 1
        if not call.get("billed"):
            continue
        usage = call.get("usage") or {}
        input_tokens += usage.get("input_tokens") or 0
        output_tokens += usage.get("output_tokens") or 0
        cost = call.get("cost") or {}
        if cost.get("complete"):
            usd += cost["usd"]
        else:
            incomplete += 1
    times = [event["at"] for event in events if "at" in event]
    duration = None
    if len(times) > 1:
        duration = (datetime.fromisoformat(times[-1]) - datetime.fromisoformat(times[0])).total_seconds() * 1000
    return {"calls": counts, "billed_calls": sum(1 for c in unique.values() if c.get("billed")),
            "input_tokens": input_tokens, "output_tokens": output_tokens, "estimated_usd": round(usd, 8),
            "complete": incomplete == 0, "incomplete_calls": incomplete, "rates_as_of": RATES["as_of"],
            "duration_ms": round(duration, 1) if duration is not None else None}
