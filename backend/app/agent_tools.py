"""Gemini tool implementations. Approval actions are browser-only."""

import json
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.audit import log_audit
from app.activity import record
from app.guardrails import check_guardrails
from app.search import Filters, record_match, search
from app.purchases import start_purchase


def search_catalog_impl(db: Session, session_id: str, category=None, max_price_inr=None, tags=None,
                        query=None, in_stock=False, *, track=True) -> dict:
    try:
        filters = Filters(query=query, category=category, tags=tags, max_price_inr=max_price_inr, in_stock=in_stock)
    except ValidationError:
        return {"error": "Check the search text, tags and price filters.", "products": []}
    result = search(db, filters)
    if track:
        record_match(db, filters, result)
        record(db, session_id, "ai_search", result.products[0].id if result.products else None)
    products, stock = result.products, result.stock
    results = [
        {
            "id": p.id, "name": p.name, "description": p.description, "price_inr": p.price_inr,
            "category": p.category, "stock": stock[p.id], "tags": json.loads(p.tags) if p.tags else [],
        }
        for p in products
    ]
    log_audit(db, session_id, "catalog_query", {
        "filters": {"category": category, "max_price_inr": max_price_inr, "tags": tags},
        "result_count": len(results), "mode": result.mode, "in_stock": filters.in_stock,
    })
    return {"products": results}


def check_guardrails_impl(db: Session, session_id: str, product_id: str) -> dict:
    return check_guardrails(db, product_id, session_id)


def create_order_impl(db: Session, session_id: str, product_id: str, request_key: str) -> dict:
    try:
        return start_purchase(db, session_id, product_id, request_key)
    except HTTPException as exc:
        db.rollback()
        return {"error": exc.detail}
