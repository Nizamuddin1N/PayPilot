"""Buyer agent: Gemini + function calling (plan section 4). Tool schemas and the
call pattern (types.FunctionDeclaration, types.Tool, part.function_call,
part.function_call.args) follow section 4.1/4.2 exactly."""

import uuid

from fastapi import HTTPException
from google import genai
from google.genai import types
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_exponential

from app.agent_tools import check_guardrails_impl, create_order_impl, search_catalog_impl
from app import agent_monitor, cart, shopping_memory
from app.purchases import start_purchase
from app.audit import log_audit
from app.config import GEMINI_API_KEY, GEMINI_MODEL
from app.sessions import run_with_memory
from app.upsell import suggest_upsell

client = genai.Client(api_key=GEMINI_API_KEY)

search_catalog_decl = types.FunctionDeclaration(
    name="search_catalog",
    description="Find products. Pass the user's need or product name as query. Apply explicit budget as max_price_inr. Only use exact tags/categories when known. Stock zero means unavailable.",
    parameters=types.Schema(
        type="OBJECT",
        properties={
            "query": types.Schema(type="STRING"),
            "in_stock": types.Schema(type="BOOLEAN"),
            "category": types.Schema(type="STRING"),
            "max_price_inr": types.Schema(type="INTEGER"),
            "tags": types.Schema(type="ARRAY", items=types.Schema(type="STRING")),
        },
    ),
)

check_guardrails_decl = types.FunctionDeclaration(
    name="check_guardrails",
    description="Check current merchant and buyer limits. For an explicit purchase needing confirmation, request create_order to show the buyer an approval dialog. Chat replies cannot grant approval.",
    parameters=types.Schema(
        type="OBJECT",
        properties={
            "product_id": types.Schema(type="STRING"),
        },
        required=["product_id"],
    ),
)

create_order_decl = types.FunctionDeclaration(
    name="create_order",
    description="For an explicit purchase request, start checkout for one product. If confirmation is needed, call this to display the approval buttons. Never approve or claim payment.",
    parameters=types.Schema(
        type="OBJECT",
        properties={"product_id": types.Schema(type="STRING")},
        required=["product_id"],
    ),
)

def cart_tool(name, description, **parameters):
    return types.FunctionDeclaration(name=name, description=description,
        parameters=types.Schema(type="OBJECT", properties={
            key: types.Schema(type=value) for key, value in parameters.items()
        }, required=list(parameters)) if parameters else None)


tools = types.Tool(function_declarations=[
    search_catalog_decl, check_guardrails_decl, create_order_decl,
    cart_tool("view_cart", "Read current cart items, availability, total INR and version."),
    cart_tool("add_to_cart", "Add units. For multiple products use the cart instead of separate orders.",
              product_id="STRING", quantity="INTEGER"),
    cart_tool("remove_from_cart", "Remove a product from the cart.", product_id="STRING"),
    cart_tool("update_quantity", "Set an item's absolute quantity.", product_id="STRING", quantity="INTEGER"),
    cart_tool("checkout_cart", "Only on explicit checkout, use the latest version returned by view_cart. "
              "Never split a cart to bypass limits or claim payment.", version="STRING"),
])


class LLMUnavailableError(Exception):
    pass


@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=1, min=2, max=20), reraise=True)
def call_gemini(contents, *, preferences=None):
    return client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(tools=[tools], system_instruction=preferences),
    )


def execute_tool(db: Session, session_id: str, fn_name: str, fn_args: dict, request_key: str, step=0) -> dict:
    try:
        if fn_name == "view_cart":
            return cart.view(db, session_id)
        if fn_name in {"add_to_cart", "update_quantity", "remove_from_cart"}:
            qty = fn_args.get("quantity", 1 if fn_name != "update_quantity" else None)
            if isinstance(qty, float) and qty.is_integer():
                qty = int(qty)
            return cart.change(db, session_id, fn_name, fn_args.get("product_id"), qty,
                               f"{request_key}:step:{step}", ai=True)
        if fn_name == "checkout_cart":
            version = fn_args.get("version")
            if not isinstance(version, str) or len(version) != 64:
                return {"error": "Review the cart before checkout."}
            return start_purchase(db, session_id, "", request_key, cart_version=version)
    except HTTPException as exc:
        db.rollback()
        return {"error": exc.detail}
    if fn_name in ("check_guardrails", "create_order") and not isinstance(fn_args.get("product_id"), str):
        return {"error": "Please choose a product before starting checkout."}
    if fn_name == "search_catalog":
        return search_catalog_impl(
            db, session_id,
            category=fn_args.get("category"),
            query=fn_args.get("query"), in_stock=fn_args.get("in_stock", False),
            max_price_inr=fn_args.get("max_price_inr"),
            tags=fn_args.get("tags"),
        )
    if fn_name == "check_guardrails":
        return check_guardrails_impl(db, session_id, fn_args["product_id"])
    if fn_name == "create_order":
        return create_order_impl(db, session_id, fn_args["product_id"], request_key)
    return {"error": f"unknown tool {fn_name}"}


def run_agent_turn(db: Session, session_id: str, user_message: str, request_key: str | None = None) -> dict:
    """Returns {"reply": str, "order": dict | None}. `order` carries the most
    recent successful create_order result from this turn, if any — the frontend
    needs that structured data to open Razorpay Checkout; it can't be parsed back
    out of the model's prose reply."""
    request_key = request_key or str(uuid.uuid4())
    return run_with_memory(session_id, lambda history: _turn(db, session_id, user_message, request_key, history))


def _turn(db, session_id, user_message, request_key, contents):
    watch = agent_monitor.Watch()
    # Stopped turns end on a user/tool response. sessions skips incomplete turns.
    result = _execute_turn(db, session_id, user_message, request_key, contents, watch)
    log_audit(db, session_id, "agent_turn", dict(rounds=watch.rounds, calls=watch.calls,
                                                 outcome=watch.outcome))
    return result


def _execute_turn(db, session_id, user_message, request_key, contents, watch):
    schemas = {tool.name: tool.parameters for tool in tools.function_declarations}

    def stop(code):
        cart.lock_buyer(db, session_id)
        paused = agent_monitor.report_locked(db, session_id, request_key, code)
        db.commit()
        watch.outcome = "Stopped — " + agent_monitor.REASONS[code]
        reply = watch.outcome + ". Review your cart and narrow your request."
        if paused:
            reply += " AI paused for one hour. Open AI security for details."
        return {"reply": reply, "order": None}

    preferences = shopping_memory.instruction(db, session_id)
    def generate():
        if preferences:
            return call_gemini(contents, preferences=preferences)
        return call_gemini(contents)

    contents.append(types.Content(role="user", parts=[types.Part(text=user_message)]))
    last_order = None
    purchase = None
    cart_error = False

    try:
        response = generate()
    except Exception as e:
        watch.outcome = "Unavailable"
        log_audit(db, session_id, "llm_unavailable", {"stage": "initial_call", "error": f"{type(e).__name__}: {e}"})
        return {"reply": "The assistant is briefly unavailable, please retry in a moment.", "order": None, "upsell": None}

    while True:
        candidate = response.candidates[0] if response.candidates else None
        if not candidate or not candidate.content or not candidate.content.parts:
            watch.outcome = "Unavailable"
            log_audit(db, session_id, "llm_unavailable", {"stage": "empty_response"})
            return {"reply": "The assistant could not answer. Please try again.", "order": None}
        calls = [part.function_call for part in candidate.content.parts if part.function_call]
        if not calls:
            break
        violation = watch.inspect(calls, schemas)
        if violation:
            return stop(violation)
        contents.append(candidate.content)  # the model's turn, including function_call parts
        function_response_parts = []

        for call in calls:
            fn_name = call.name
            fn_args = dict(call.args or {})

            log_audit(db, session_id, f"{fn_name}_requested", fn_args)
            buying = fn_name in agent_monitor.PURCHASE
            if cart_error and buying:
                result = {"error": "A cart change failed. Review the cart before checkout."}
            else:
                watch.calls += 1
                result = execute_tool(db, session_id, fn_name, fn_args, request_key, watch.calls)
            if "error" in result:
                watch.outcome = "Tool error"
                if fn_name in agent_monitor.EDITS:
                    cart_error = True
            if buying:
                purchase = result
                last_product_id = fn_args.get("product_id")
            log_audit(db, session_id, f"{fn_name}_result", result)

            function_response_parts.append(
                types.Part.from_function_response(name=fn_name, response=result)
            )

        contents.append(types.Content(role="user", parts=function_response_parts))

        # Stop after the first purchase attempt. Only a separate browser route can approve.
        if purchase is not None:
            if "approval_id" in purchase:
                watch.outcome = "Approval required"
                reply = "Review this purchase and choose Approve or Reject below."
            elif "error" in purchase:
                watch.outcome = "Checkout blocked or failed"
                reply = purchase["error"]
            else:
                last_order = purchase
                watch.outcome = "Checkout ready"
                reply = "Your order is ready for payment."
            contents.append(types.Content(role="model", parts=[types.Part(text=reply)]))
            return {"reply": reply, "order": last_order,
                    "approval": purchase if "approval_id" in purchase else None,
                    "upsell": suggest_upsell(db, session_id, last_product_id) if last_order and last_product_id else None}

        if watch.rounds >= agent_monitor.MAX_ROUNDS:
            return stop("budget")
        try:
            response = generate()
        except Exception as e:
            watch.outcome = "Unavailable"
            log_audit(db, session_id, "llm_unavailable", {"stage": "after_tool_call", "error": f"{type(e).__name__}: {e}"})
            return {"reply": "The assistant is briefly unavailable, please retry in a moment.", "order": last_order, "upsell": None}

    contents.append(candidate.content)  # persist the assistant's final reply for the next turn
    final_text = "".join(part.text for part in candidate.content.parts if part.text)

    return {"reply": final_text, "order": None, "upsell": None}
