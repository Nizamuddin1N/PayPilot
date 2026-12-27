"""MCP catalog adapter. The merchant API owns storage and filtering."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import urlopen

from mcp.server.mcpserver import MCPServer

BASE = os.getenv("TRUSTRAIL_API_BASE", "http://127.0.0.1:8000").rstrip("/")
mcp = MCPServer(name="agentic-commerce-catalog", version="1.0.0")


def _get(path):
    try:
        with urlopen(BASE + "/api/catalog" + path, timeout=8) as response:
            return json.load(response)
    except HTTPError as exc:
        return {"error": "product not found" if exc.code == 404 else "catalog request failed"}
    except URLError:
        return {"error": "catalog unavailable"}


@mcp.tool(description="Search by natural language, category, maximum rupees, stock or tags.")
def search_catalog(category: str | None = None, max_price_inr: int | None = None,
                   tags: list[str] | None = None, query: str | None = None, in_stock: bool = False) -> dict:
    filters = {"category": category, "max_price": max_price_inr, "tags": ",".join(tags or []),
               "q": query, "in_stock": in_stock}
    result = _get("?" + urlencode({k: v for k, v in filters.items() if v is not None}))
    return {"products": result} if isinstance(result, list) else result


@mcp.tool(description="Get the current price and availability snapshot for a product.")
def get_quote(product_id: str) -> dict:
    return _get("/" + quote(product_id, safe="") + "/quote")


if __name__ == "__main__":
    mcp.run(transport="stdio")
