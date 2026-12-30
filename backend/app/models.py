from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, String, Text, TIMESTAMP
from sqlalchemy.sql import func

from app.database import Base

# audit_log.event_type values (plan section 2): catalog_query, candidate_selected,
# guardrail_check, guardrail_blocked, confirmation_requested, payment_initiated,
# payment_result, failure_handled, llm_unavailable


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('customer','merchant','admin')"),)
    id = Column(String, primary_key=True)
    email = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(String, nullable=False)


class LimitFields:
    max_txn_inr = Column(Integer)
    max_daily_spend_inr = Column(Integer)
    max_monthly_spend_inr = Column(Integer)
    max_daily_orders = Column(Integer)
    confirm_above_inr = Column(Integer)
    blocked_categories = Column(Text, nullable=False, default="[]")


class SpendingLimits(LimitFields, Base):
    """Existing customer preferences remain shared across checkout channels."""
    __tablename__ = "spending_limits"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)


class ChannelLimits(LimitFields, Base):
    __tablename__ = "channel_limits"
    __table_args__ = (CheckConstraint("channel IN ('manual','ai')"),)
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    channel = Column(String, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=True)


class AIPause(Base):
    """Temporary suspensions expire on read. Permanent stops use ChannelLimits."""
    __tablename__ = "ai_pauses"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    until = Column(TIMESTAMP, nullable=False)


class Login(Base):
    __tablename__ = "logins"
    token_hash = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    expires_at = Column(TIMESTAMP, nullable=False)


class Product(Base):
    """Agent-readable catalog entry. price_inr is WHOLE RUPEES (see plan section 0)."""

    __tablename__ = "products"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(Text)
    price_inr = Column(Integer, nullable=False)
    category = Column(String, nullable=False)
    stock = Column(Integer, nullable=False)
    policy_returns = Column(Text)
    policy_shipping = Column(Text)
    tags = Column(Text)  # JSON array, stored as string


class Order(Base):
    """Transaction lifecycle. amount_inr is WHOLE RUPEES; paise conversion happens
    only in app.razorpay_client.create_razorpay_order()."""

    __tablename__ = "orders"

    id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False)
    razorpay_order_id = Column(String)
    razorpay_payment_id = Column(String)
    product_id = Column(String, nullable=False)
    amount_inr = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="created")
    created_at = Column(TIMESTAMP, server_default=func.now())


class PurchaseIntent(Base):
    """A durable request, created before any provider order. Its ID doubles as the local order ID."""

    __tablename__ = "purchase_intents"

    id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False, index=True)
    request_key = Column(String, unique=True, nullable=False)
    product_id = Column(String, nullable=False)
    amount_inr = Column(Integer, nullable=False)
    status = Column(String, nullable=False)
    expires_at = Column(TIMESTAMP, nullable=False)


class Cart(Base):
    __tablename__ = "carts"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    revision = Column(String, nullable=False)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (CheckConstraint("quantity BETWEEN 1 AND 99"),)
    user_id = Column(String, ForeignKey("carts.user_id"), primary_key=True)
    product_id = Column(String, ForeignKey("products.id"), primary_key=True)
    quantity = Column(Integer, nullable=False)


class CartPrice(Base):
    """Separate snapshot so existing cart tables need no schema alteration."""
    __tablename__ = "cart_prices"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    product_id = Column(String, primary_key=True)
    price_inr = Column(Integer, nullable=False)


class RecoveredCart(Base):
    __tablename__ = "recovered_carts"
    order_id = Column(String, ForeignKey("orders.id"), primary_key=True)
    action = Column(String, nullable=False)


class SecurityEvent(Base):
    __tablename__ = "security_events"
    __table_args__ = (Index("ix_security_buyer_time", "user_id", "created_at"),)
    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    channel = Column(String, nullable=False)
    amount_inr = Column(Integer)
    score = Column(Integer, nullable=False)
    evidence = Column(Text, nullable=False)
    created_at = Column(TIMESTAMP, nullable=False, index=True)
    verified_at = Column(TIMESTAMP)


class ShoppingMemory(Base):
    __tablename__ = "shopping_memory"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    revision = Column(String, nullable=False)
    preferences = Column(Text, nullable=False)


class CartChange(Base):
    __tablename__ = "cart_changes"
    user_id = Column(String, ForeignKey("carts.user_id"), primary_key=True)
    request_key = Column(String, primary_key=True)
    operation = Column(String, nullable=False)


class OrderItem(Base):
    """Frozen line prices from approval through payment. Intent and order share an ID."""
    __tablename__ = "order_items"
    __table_args__ = (CheckConstraint("quantity > 0"),)
    order_id = Column(String, ForeignKey("purchase_intents.id"), primary_key=True)
    product_id = Column(String, ForeignKey("products.id"), primary_key=True, index=True)
    name = Column(String, nullable=False)
    quantity = Column(Integer, nullable=False)
    price_inr = Column(Integer, nullable=False)
    cart_version = Column(String)


class Reservation(Base):
    __tablename__ = "inventory_reservations"
    order_id = Column(String, ForeignKey("orders.id"), primary_key=True)
    expires_at = Column(TIMESTAMP, nullable=False, index=True)
    status = Column(String, nullable=False)


class Guardrail(Base):
    """Bounds the agent operates within. All amounts are WHOLE RUPEES (plan section 0)."""

    __tablename__ = "guardrails"

    id = Column(Integer, primary_key=True)
    max_txn_inr = Column(Integer, nullable=False)
    confirm_above_inr = Column(Integer, nullable=False)
    blocked_categories = Column(Text)  # JSON array, stored as string
    max_daily_spend_inr = Column(Integer, nullable=False)


class SearchHit(Base):
    """One top match per explicit text search. No query text or buyer identity."""
    __tablename__ = "search_hits"
    id = Column(String, primary_key=True)
    product_id = Column(String, nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), index=True, nullable=False)


class ActivityProfile(Base):
    __tablename__ = "activity_profiles"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    revision = Column(String, nullable=False)
    enabled = Column(Boolean, nullable=False)
    summary = Column(Text)
    due_at = Column(TIMESTAMP, index=True)
    expires_at = Column(TIMESTAMP)


class ActivityEvent(Base):
    __tablename__ = "user_activity_events"
    __table_args__ = (Index("ix_activity_timeline", "user_id", "created_at"),)
    user_id = Column(String, ForeignKey("activity_profiles.user_id"), primary_key=True)
    event_id = Column(String, primary_key=True)
    kind = Column(String, nullable=False)
    product_id = Column(String)
    seconds = Column(Integer)
    created_at = Column(TIMESTAMP, nullable=False)


class AuditLog(Base):
    """Every decision + action, timestamped. detail is structured JSON (as text),
    not free text; amounts inside it are rupees, matching amount_inr everywhere else."""

    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String, nullable=False)
    event_type = Column(String, nullable=False)
    detail = Column(Text, nullable=False)  # JSON, stored as string
    created_at = Column(TIMESTAMP, server_default=func.now())
