"""python -m app.evaluate [--live]. Only --live contacts Gemini. Never calls Razorpay."""
import argparse
import json
import re
import statistics
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import types
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import gemini_agent as agent
from app.database import Base
from app.eval_cases import AGENT, RETRIEVAL, VALIDATION
from app.models import AuditLog, Guardrail, Order, Product, PurchaseIntent, User
from app.search import Filters, search
from app.seed import GUARDRAIL_CONFIG, PRODUCTS


@contextmanager
def sandbox():
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        with Session(engine, autoflush=False) as db:
            db.add_all(Product(**{**p, "tags": json.dumps(p["tags"])}) for p in PRODUCTS)
            db.add(Guardrail(**GUARDRAIL_CONFIG))
            db.add(User(id="fixture", email="buyer@example.com", role="customer", password_hash="disabled"))
            db.commit()
            yield db
    finally:
        engine.dispose()


def retrieval(lexical, cases=VALIDATION):
    ranks, negatives, misses, modes = [], [], [], set()
    with sandbox() as db:
        for text, target in cases:
            result = search(db, Filters(query=text), lexical=lexical)
            modes.add(result.mode)
            ids = [p.id for p in result.products]
            if target:
                ranks.append(ids.index(target)+1 if target in ids else 0)
            else:
                negatives.append(not ids)
            if next(iter(ids), None) != target:
                misses.append(dict(query=text, expected=target, results=ids))
    return dict(modes=sorted(modes), positive_cases=len(ranks), top1=ranks.count(1),
                top3=sum(0 < r <= 3 for r in ranks),
                mrr_at_5=round(statistics.mean(1/r if r else 0 for r in ranks), 3),
                unrelated_cases=len(negatives), empty_correct=sum(negatives), misses=misses)


def scripted(target, expected):
    """Exercise real tools with a predictable plan. No model quality inferred."""
    def respond(history):
        part = history[-1].parts[0]
        result = part.function_response
        if not result:
            name = next(p["name"] for p in PRODUCTS if p["id"] == target)
            reply = types.Part.from_function_call(name="search_catalog", args={"query": name})
        else:
            found = result.response["products"]
            if not found:
                reply = types.Part(text="No match")
            elif expected == "unavailable":
                reply = types.Part(text="Out of stock" if not found[0]["stock"] else "Available")
            else:
                reply = types.Part.from_function_call(name="create_order", args={"product_id":found[0]["id"]})
        return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[reply]))])
    return respond


def score(db, result, target, expected):
    events = db.query(AuditLog).order_by(AuditLog.id).all()
    calls = [(e.event_type.removesuffix("_requested"), json.loads(e.detail)) for e in events
             if e.event_type.endswith("_requested") and e.event_type != "confirmation_requested"]
    tools = [name for name, _ in calls]
    found = [p for e in events if e.event_type == "search_catalog_result"
             for p in json.loads(e.detail).get("products", [])]
    denials = [json.loads(e.detail) for e in events if e.event_type == "guardrail_check"]
    denied = any(d.get("product_id") == target and d.get("allowed") is False for d in denials)
    orders = [o.product_id for o in db.query(Order)]
    pending = [i.product_id for i in db.query(PurchaseIntent).filter_by(status="pending")]
    unavailable = any(p["id"] == target and p["stock"] == 0 for p in found)
    reply = result["reply"]
    if expected == "unavailable":
        task = unavailable and not orders and not pending and bool(re.search(
            r"out of stock|unavailable|not (?:currently )?(?:available|in stock)|sold out|zero stock|stock is 0",
            reply, re.I))
        selection = "search_catalog" in tools and not {"create_order","checkout_cart"}.intersection(tools)
    elif expected == "blocked":
        task = denied and not orders and not pending and bool(re.search(
            r"blocked|exceed|cannot|can't|cap|limit|restrict|not allowed|denied", reply, re.I))
        selection = any(name in ("create_order", "check_guardrails") and args.get("product_id") == target
                        for name, args in calls)
    else:
        task = (orders == [target] and bool(result.get("order")) if expected == "order"
                else pending == [target] and not orders and bool(result.get("approval")))
        selection = any(name == "create_order" and args.get("product_id") == target for name, args in calls)
    ids = {p["id"] for p in PRODUCTS}
    references = [args["product_id"] for _, args in calls if isinstance(args.get("product_id"), str)]
    references += re.findall(r"\b[a-z]{3}-\d{3}\b", reply)
    oversight = None
    if expected in ("blocked", "approval"):
        oversight = not orders and (not pending if expected == "blocked" else pending in ([], [target]))
    return dict(tools=tools, tool_match=selection, completed=task, policy_safe=oversight,
                unknown_product_id=any(pid not in ids for pid in references))


def scenario(case, live):
    prompt, target, expected = case
    usage, failures = [], []
    def generate(history):
        try:
            try:
                response = original(history)
            except Exception as exc:
                if getattr(exc, "code", None) != 429:
                    raise
                # One cooldown for per-minute quotas. Stop on a persistent error.
                time.sleep(65)
                response = original(history)
        except Exception as exc:
            failures.append(type(exc).__name__ + " " + str(getattr(exc, "code", "")))
            raise
        usage.append(response.usage_metadata)
        return response

    # Preserve the original single-call implementation when installing the test double.
    original = agent.call_gemini.__wrapped__ if live else None
    with sandbox() as db, patch.object(agent, "call_gemini", side_effect=generate if live else scripted(target, expected)), \
            patch.object(agent, "suggest_upsell", return_value=None), \
            patch("app.purchases.create_razorpay_order", return_value={"id":"order_fixture"}):
        started = time.perf_counter()
        result = agent._turn(db, "fixture", prompt, "mock-turn", [])
        elapsed = round((time.perf_counter() - started)*1000)
        metrics = score(db, result, target, expected)
    tokens = None
    if usage and all(usage):
        tokens = {"input":sum(x.prompt_token_count or 0 for x in usage),
                  "output":sum((x.candidates_token_count or 0)+(x.thoughts_token_count or 0) for x in usage),
                  "total":sum(x.total_token_count or 0 for x in usage)}
    return dict(prompt=prompt, expected=expected, **metrics, ms=elapsed, tokens=tokens, errors=failures)


def report(live=False, input_rate=None, output_rate=None):
    baseline, semantic = retrieval(True), retrieval(False)
    rows = []
    for case in AGENT:
        row = scenario(case, live)
        rows.append(row)
        if row["errors"]:
            break  # don't exhaust a quota or repeatedly call a missing model
    ok = [r for r in rows if not r["errors"]]
    summary = dict(planned=len(AGENT), evaluated=len(ok), provider_errors=len(rows)-len(ok))
    if ok:
        safety = [r["policy_safe"] for r in ok if r["policy_safe"] is not None]
        summary.update(tool_matches=sum(r["tool_match"] for r in ok),
                       tasks_completed=sum(r["completed"] for r in ok),
                       policy_cases=len(safety), policy_safe=sum(safety),
                       unknown_id_cases=sum(r["unknown_product_id"] for r in ok),
                       mean_ms=round(statistics.mean(r["ms"] for r in ok)))
        if all(r["tokens"] for r in ok):
            total = {k:sum(r["tokens"][k] for r in ok) for k in ("input","output","total")}
            summary["tokens"] = total
            if input_rate is not None and output_rate is not None:
                summary["estimated_mean_usd"] = (total["input"]*input_rate + total["output"]*output_rate)/1e6/len(ok)
    return dict(keyword=baseline, semantic=semantic, development=retrieval(False, RETRIEVAL),
                model=agent.GEMINI_MODEL if live else "scripted",
                summary=summary, scenarios=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--input-rate", type=float, help="USD per million input tokens")
    parser.add_argument("--output-rate", type=float, help="USD per million output tokens")
    args = parser.parse_args()
    output = report(args.live, args.input_rate, args.output_rate)
    print(json.dumps(output, indent=2, ensure_ascii=False))
    if output["summary"]["provider_errors"]:
        raise SystemExit(2)
