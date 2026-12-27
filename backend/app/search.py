"""Shared catalog retrieval. The secondary database stores public product vectors only."""
import hashlib
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass

import psycopg
from pydantic import BaseModel, Field
from sqlalchemy import func, or_

from app.embeddings import REVISION, encode
from app.inventory import available
from app.models import Product, SearchHit

log = logging.getLogger(__name__)
# Short usage descriptions supplement terse vendor specifications.
USES = {
    "ele-004": "Portable backup battery pack. Recharge a mobile phone while travelling without a wall socket.",
    "ele-005": "Monitor exercise and heart rate with a wearable activity tracker.",
    "ele-002": "Fast charging from a wall outlet for compatible USB-C devices.",
    "ele-001": "Listen to music privately without cables.",
    "ele-003": "Typing at a computer.",
    "ele-006": "Play music out loud.",
    "app-002": "Footwear for jogging and exercise.",
    "app-005": "Hold trousers in place with an adjustable waist buckle.",
    "hom-002": "Cook meals, fry and simmer food on the stove.",
    "hom-003": "Light a study table for reading at night.",
    "hom-005": "Heat and boil water for hot drinks, tea or coffee.",
    "hom-001": "Carry cold drinking water on trips.",
    "bok-001": "Taking handwritten notes during classes and meetings.",
}


class Filters(BaseModel):
    query: str | None = Field(default=None, max_length=300)
    category: str | None = Field(default=None, max_length=100)
    tags: list[str] | None = Field(default=None, max_length=32)
    max_price_inr: int | None = Field(default=None, ge=0, le=2147483647)
    in_stock: bool = False
    limit: int | None = Field(default=None, ge=1, le=50)


@dataclass
class Results:
    products: list
    stock: dict
    mode: str


def document(p):
    return " ".join((p.name, p.description or "", p.category,
                     " ".join(json.loads(p.tags or "[]")), USES.get(p.id, "")))


def connection():
    if os.getenv("SEARCH_USE_PRIMARY") == "1":
        return psycopg.connect(os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1),
                               connect_timeout=5, options="-c statement_timeout=5000")
    return psycopg.connect(host=os.getenv("SEARCH_DB_HOST", "127.0.0.1"),
                           port=int(os.getenv("SEARCH_DB_PORT", "55440")), dbname="trustrail_search",
                           user="search", password=os.environ["SEARCH_DB_PASSWORD"],
                           connect_timeout=2, options="-c statement_timeout=3000")


def vector_scores(docs, query):
    # Cache by model and content, so a product edit never reuses a stale embedding.
    keys = {pid: hashlib.sha256((REVISION + text).encode()).hexdigest()
            for pid, text in docs.items()}
    with connection() as conn:
        existing = {r[0] for r in conn.execute(
            "SELECT digest FROM product_vectors WHERE digest = ANY(%s)", (list(keys.values()),))}
        missing = [(digest, json.dumps(encode(docs[pid]))) for pid, digest in keys.items()
                   if digest not in existing]
        if missing:
            with conn.cursor() as cur:
                cur.executemany("INSERT INTO product_vectors VALUES (%s, %s::vector) ON CONFLICT DO NOTHING", missing)
        scores = dict(conn.execute(
            "SELECT digest, 1 - (embedding <=> %s::vector) FROM product_vectors WHERE digest = ANY(%s)",
            (json.dumps(query), list(keys.values()))))
    return {pid: scores[key] for pid, key in keys.items()}


def similarities(docs, text):
    try:
        query = encode(text)
        if os.getenv("SEARCH_DB_PASSWORD") or os.getenv("SEARCH_USE_PRIMARY") == "1":
            try:
                return vector_scores(docs, query), "pgvector"
            except psycopg.Error:
                log.warning("Vector index unavailable. Using local cosine similarity.")
        return {pid: sum(x*y for x, y in zip(query, encode(doc)))
                for pid, doc in docs.items()}, "local"
    except (ImportError, OSError, RuntimeError, ValueError):
        log.warning("Local encoder unavailable. Using keyword matches.")
        return {}, "keyword"


def words(text):
    return set(re.findall(r"\w+", text.casefold())) - set(
        "a the and for on of with to i need me my can something that in is please find show want".split())


def rank(products, text, *, lexical=False):
    docs = {p.id: document(p) for p in products}
    scores, mode = ({}, "keyword") if lexical else similarities(docs, text)
    tokens = words(text)
    ranked = []
    for p in products:
        exact = text.casefold() in (p.id.casefold(), p.name.casefold())
        overlap = len(tokens & words(docs[p.id])) / max(len(tokens), 1)
        semantic = scores.get(p.id, 0)
        # Weak semantic matches need supporting terms. A shared generic word alone
        # (e.g. food) is not enough to override a low similarity score.
        if exact or (not scores and overlap > 0) or semantic >= .33 or (
                overlap > 0 and semantic >= .26) or (tokens and overlap == 1):
            ranked.append((2 * exact + semantic + .24 * overlap, p))
    ranked.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [p for score, p in ranked if score >= ranked[0][0] * .64], mode


def record_match(db, filters, result):
    if (filters.query or "").strip() and result.products:
        db.add(SearchHit(id=uuid.uuid4().hex, product_id=result.products[0].id))
        return True
    return False


def search(db, filters, *, lexical=False):
    query = db.query(Product)
    text = (filters.query or "").strip()
    if text:
        # An exact product request must not silently become a substitute when
        # a price, stock or other hard filter excludes that product.
        exact = or_(func.lower(Product.id) == text.lower(), func.lower(Product.name) == text.lower())
        if db.query(Product.id).filter(exact).first():
            query = query.filter(exact)
    if filters.category:
        query = query.filter(Product.category == filters.category)
    if filters.max_price_inr is not None:
        query = query.filter(Product.price_inr <= filters.max_price_inr)
    products = query.order_by(Product.id).all()
    wanted = {t.strip().casefold() for t in filters.tags or [] if t.strip()}
    if wanted:
        products = [p for p in products if wanted.intersection(
            t.casefold() for t in json.loads(p.tags or "[]"))]
    stock = available(db, products)
    if filters.in_stock:
        products = [p for p in products if stock[p.id] > 0]
    mode = "filters"
    if products and text:
        products, mode = rank(products, text, lexical=lexical)
    limit = filters.limit or (5 if text else None)
    return Results(products[:limit], stock, mode)


if __name__ == "__main__":
    from app.database import SessionLocal
    with connection() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("CREATE TABLE IF NOT EXISTS product_vectors (digest text PRIMARY KEY, embedding vector(384) NOT NULL)")
    with SessionLocal() as db:
        docs = {p.id: document(p) for p in db.query(Product)}
        print("Indexed products:", len(vector_scores(docs, encode("test"))))
