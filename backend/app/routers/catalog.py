import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Product
from app.inventory import available
from app.search import Filters, record_match, search
from app.schemas import ProductOut, QuoteOut

router = APIRouter(tags=["catalog"])


def _to_out(p: Product, stock: int) -> ProductOut:
    return ProductOut(
        id=p.id,
        name=p.name,
        description=p.description,
        price_inr=p.price_inr,
        category=p.category,
        stock=stock,
        policy_returns=p.policy_returns,
        policy_shipping=p.policy_shipping,
        tags=json.loads(p.tags) if p.tags else [],
    )


@router.get("/api/catalog", response_model=list[ProductOut])
def get_catalog(
    response: Response,
    category: Optional[str] = Query(None, max_length=100),
    max_price: Optional[int] = Query(None, ge=0, le=2147483647),
    tags: Optional[str] = Query(None, max_length=500),
    q: Optional[str] = Query(None, max_length=300),
    in_stock: bool = False,
    limit: Optional[int] = Query(None, ge=1, le=50),
    db: Session = Depends(get_db),
):
    parts = tags.split(",") if tags else []
    if len(parts) > 32:
        raise HTTPException(422, "Too many tags")
    filters = Filters(query=q, category=category, tags=parts, max_price_inr=max_price,
                      in_stock=in_stock, limit=limit)
    result = search(db, filters)
    response.headers["X-Search-Mode"] = result.mode
    products = [_to_out(p, result.stock[p.id]) for p in result.products]
    if record_match(db, filters, result):
        db.commit()
    return products


@router.get("/api/catalog/{product_id}/quote", response_model=QuoteOut)
def get_quote(product_id: str, db: Session = Depends(get_db)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="product not found")

    expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    return QuoteOut(
        product_id=product.id,
        price_inr=product.price_inr,
        available=available(db, [product])[product.id] > 0,
        quote_expires_at=expires.isoformat(),
    )
