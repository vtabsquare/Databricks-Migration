r"""Lightweight, zero-cost Sample Retail REST API with bulk data (10,000+ rows) for local Migration AI Studio testing.

Run with:
  backend\.venv\Scripts\python.exe -m uvicorn scripts.sample_rest_api:app --host 127.0.0.1 --port 9000
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, Query

app = FastAPI(title="Sample Retail REST API", version="1.2.0")


def _build_bulk_data() -> dict[str, list[dict]]:
    countries = ["US", "UK", "IN", "CA", "SG", "AU", "DE", "FR", "JP", "NL"]
    first_names = ["Alice", "Bob", "Charlie", "Diana", "Ethan", "Fiona", "George", "Hannah", "Ian", "Julia"]
    last_names = ["Johnson", "Smith", "Patel", "Lopez", "Kim", "Chen", "Miller", "Davis", "Wright", "Nair"]
    categories = ["Electronics", "Accessories", "Networking", "Storage", "Peripherals"]
    pay_methods = ["CARD", "UPI", "WIRE", "WALLET"]
    base_dt = datetime(2026, 1, 1, 8, 0, 0, tzinfo=timezone.utc)

    customers = [
        {
            "CustomerID": i,
            "CustomerName": f"{first_names[(i - 1) % 10]} {last_names[((i - 1) // 10) % 10]} #{i}",
            "Email": f"customer{i}@example.com",
            "Country": countries[(i - 1) % len(countries)],
            "CreatedAt": (base_dt + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        for i in range(1, 1001)  # 1,000 distinct customers
    ]

    products = [
        {
            "ProductID": 100 + i,
            "ProductName": f"{categories[(i - 1) % len(categories)]} Model-{i:03d}",
            "Category": categories[(i - 1) % len(categories)],
            "UnitPrice": round(19.99 + ((i * 37.5) % 1450.0), 2),
        }
        for i in range(1, 101)  # 100 distinct products
    ]

    orders: list[dict] = []
    orderitems: list[dict] = []
    payments: list[dict] = []
    oi_id = 1

    for o_idx in range(1, 5001):  # 5,000 orders, 10,000 orderitems, 5,000 payments
        order_id = 10000 + o_idx
        cust_id = ((o_idx - 1) % 1000) + 1
        order_dt = base_dt + timedelta(days=(o_idx - 1) % 300, hours=o_idx % 24, minutes=o_idx % 60)
        total_amount = 0.0

        for item_offset in range(2):
            prod = products[(o_idx + item_offset - 1) % len(products)]
            qty = ((o_idx + item_offset) % 5) + 1
            unit_price = prod["UnitPrice"]
            line_total = round(qty * unit_price, 2)
            total_amount = round(total_amount + line_total, 2)
            orderitems.append({
                "OrderItemID": oi_id,
                "OrderID": order_id,
                "ProductID": prod["ProductID"],
                "Quantity": qty,
                "UnitPrice": unit_price,
                "LineTotal": line_total,
            })
            oi_id += 1

        orders.append({
            "OrderID": order_id,
            "CustomerID": cust_id,
            "OrderDate": order_dt.strftime("%Y-%m-%d"),
            "Status": "COMPLETED" if o_idx % 10 != 0 else "PENDING",
            "TotalAmount": total_amount,
        })

        payments.append({
            "PaymentID": 50000 + o_idx,
            "OrderID": order_id,
            "PaymentMethod": pay_methods[(o_idx - 1) % len(pay_methods)],
            "Amount": total_amount,
            "PaidAt": (order_dt + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })

    return {
        "customers": customers,
        "products": products,
        "orders": orders,
        "orderitems": orderitems,
        "payments": payments,
    }


DATA = _build_bulk_data()


@app.get("/")
@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "sample-retail-rest-api",
        "counts": {k: len(v) for k, v in DATA.items()},
    }


def _paginate(rows: list[dict], page: int, limit: int) -> dict:
    start = max(0, (page - 1) * limit)
    end = start + limit
    sliced = rows[start:end]
    return {
        "data": sliced,
        "page": page,
        "limit": limit,
        "total": len(rows),
        "has_more": end < len(rows),
    }


@app.get("/{resource}")
def get_resource(
    resource: str,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=2000),
):
    rows = DATA.get(resource.lower())
    if rows is None:
        return {"data": [], "page": page, "limit": limit, "total": 0, "has_more": False}
    return _paginate(rows, page, limit)
