import uuid

from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from app.config import RAZORPAY_KEY_ID
from app.database import get_db
from app.gemini_agent import run_agent_turn
from app.auth import buyer_id
from app.sessions import clear
from app.schemas import ChatOrder, ChatRequest, ChatResponse

router = APIRouter(tags=["agent"])


@router.delete("/api/agent/memory", status_code=204)
def clear_memory(session_id: str = Depends(buyer_id)):
    clear(session_id)


@router.post("/api/agent/chat", response_model=ChatResponse)
def chat(req: ChatRequest, db: Session = Depends(get_db), session_id: str = Depends(buyer_id),
         idempotency_key: str | None = Header(None, max_length=128)):
    result = run_agent_turn(db, session_id, req.message, "chat:" + (idempotency_key or str(uuid.uuid4())))

    order = None
    if result["order"]:
        order = ChatOrder(
            items=result["order"]["items"],
            reserved_until=result["order"]["reserved_until"],
            order_id=result["order"]["order_id"],
            razorpay_order_id=result["order"]["razorpay_order_id"],
            razorpay_key_id=RAZORPAY_KEY_ID,
            amount_inr=result["order"]["amount_inr"],
            status=result["order"]["status"],
            product_name=result["order"]["product_name"],
        )

    return ChatResponse(session_id=session_id, reply=result["reply"], order=order, approval=result.get("approval"), upsell=result.get("upsell"))
