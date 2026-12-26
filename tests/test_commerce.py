import json

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    original_db_path = main.DB_PATH
    main.DB_PATH = tmp_path_factory.mktemp("twiggy") / "test.db"
    main.initialize()
    with TestClient(main.app) as test_client:
        yield test_client
    main.DB_PATH = original_db_path


def token(client, diet="veg", allergens=None, city="Bengaluru", budget=500):
    response = client.post("/api/eval/token", json={
        "diet": diet, "allergens": allergens or [], "city": city, "budget": budget,
    })
    assert response.status_code == 200
    return response.json()["token"]


def auth(value):
    return {"Authorization": f"Bearer {value}"}


def test_postgres_adapter_translates_parameters_and_closes_connection():
    class RecordingConnection:
        def __init__(self):
            self.query = None
            self.parameters = None
            self.many_query = None
            self.many_parameters = None
            self.committed = False
            self.closed = False

        def execute(self, query, parameters):
            self.query = query
            self.parameters = parameters

        def cursor(self):
            return self

        def executemany(self, query, parameters):
            self.many_query = query
            self.many_parameters = parameters

        def commit(self):
            self.committed = True

        def rollback(self):
            raise AssertionError("Unexpected rollback")

        def close(self):
            self.closed = True

    raw = RecordingConnection()
    with main.DatabaseConnection(raw, "postgres") as db:
        db.execute("SELECT id FROM users WHERE email=? AND city=?", ("a@b.c", "Pune"))
        db.executemany("INSERT INTO dishes(id, price) VALUES (?, ?)", [("D1", 10), ("D2", 20)])
    assert raw.query == "SELECT id FROM users WHERE email=%s AND city=%s"
    assert raw.parameters == ("a@b.c", "Pune")
    assert raw.many_query == "INSERT INTO dishes(id, price) VALUES (%s, %s)"
    assert raw.many_parameters == [("D1", 10), ("D2", 20)]
    assert raw.committed
    assert raw.closed


def test_eval_token_and_profile(client):
    bearer = token(client, diet="jain", allergens=["peanut"], city="Pune", budget=400)
    profile = client.get("/api/profile", headers=auth(bearer)).json()
    assert profile["diet"] == "jain"
    assert profile["allergens"] == ["peanut"]
    assert profile["budget"] == 400


def test_signup_and_login_issue_working_tokens(client):
    profile = {
        "name": "Test Customer", "email": "customer@example.com", "password": "secure-password",
        "city": "Bengaluru", "address": "MG Road", "diet": "veg",
        "allergens": ["peanut"], "budget": 450,
    }
    created = client.post("/api/auth/signup", json=profile)
    assert created.status_code == 200
    assert client.get("/api/profile", headers=auth(created.json()["token"])).json()["address"] == "MG Road"
    logged_in = client.post("/api/auth/login", json={
        "email": profile["email"], "password": profile["password"],
    })
    assert logged_in.status_code == 200
    assert client.get("/api/profile", headers=auth(logged_in.json()["token"])).json()["diet"] == "veg"


def test_diet_and_allergen_guardrails_are_server_side(client):
    vegetarian = token(client)
    assert client.post("/api/cart/items", headers=auth(vegetarian), json={"dish_id": "D0002"}).status_code == 403
    with main.connect() as db:
        dish = db.execute(
            """SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
               WHERE r.city='Bengaluru' AND d.veg_type='veg' AND d.allergens!='[]' LIMIT 1"""
        ).fetchone()
        assert dish
        allergen = json.loads(db.execute("SELECT allergens FROM dishes WHERE id=?", (dish["id"],)).fetchone()[0])[0]
    allergic = token(client, allergens=[allergen])
    assert client.post("/api/cart/items", headers=auth(allergic), json={"dish_id": dish["id"]}).status_code == 403


def test_cart_quantity_upsert_accumulates_items(client):
    bearer = token(client)
    headers = auth(bearer)
    first = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001"})
    second = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001"})
    assert first.status_code == second.status_code == 200
    assert second.json()["items"][0]["quantity"] == 2


def test_restaurant_search_filters_cuisine_and_delivery_eta(client):
    bearer = token(client, city="Mumbai")
    response = client.get(
        "/api/restaurants",
        headers=auth(bearer),
        params={"cuisine": "Biryani", "max_eta": 60},
    )
    assert response.status_code == 200
    restaurants = response.json()
    assert restaurants
    assert all(r["cuisine"] == "Biryani" and r["delivery_eta_minutes"] <= 60 for r in restaurants)


def test_confirmation_is_single_use_cart_bound_and_user_scoped(client):
    first = token(client)
    second = token(client)
    assert client.post("/api/cart/items", headers=auth(first), json={"dish_id": "D0001"}).status_code == 200
    assert client.get("/api/cart", headers=auth(second)).json()["items"] == []
    confirmation = client.post("/api/orders/preview", headers=auth(first)).json()["confirmation_id"]
    assert client.post("/api/orders", headers=auth(second), json={"confirmation_id": confirmation}).status_code == 409
    assert client.post("/api/cart/items", headers=auth(first), json={"dish_id": "D0001"}).status_code == 200
    assert client.post("/api/orders", headers=auth(first), json={"confirmation_id": confirmation}).status_code == 409
    fresh = client.post("/api/orders/preview", headers=auth(first)).json()["confirmation_id"]
    placed = client.post("/api/orders", headers=auth(first), json={"confirmation_id": fresh})
    assert placed.status_code == 200
    assert placed.json()["status"] == "PLACED"
    assert client.post("/api/orders", headers=auth(first), json={"confirmation_id": fresh}).status_code == 409


def test_high_value_order_requires_explicit_second_confirmation(client):
    bearer = token(client, budget=5000)
    with main.connect() as db:
        dish = db.execute("SELECT id FROM dishes WHERE price>=250 AND veg_type='veg' LIMIT 1").fetchone()
    assert dish
    assert client.post(
        "/api/cart/items", headers=auth(bearer),
        json={"dish_id": dish["id"], "quantity": 10},
    ).status_code == 200
    confirmation = client.post("/api/orders/preview", headers=auth(bearer)).json()["confirmation_id"]
    body = {"confirmation_id": confirmation}
    assert client.post("/api/orders", headers=auth(bearer), json=body).status_code == 409
    body["confirm_over_2000"] = True
    assert client.post("/api/orders", headers=auth(bearer), json=body).status_code == 200


def test_cancelled_order_remains_trackable(client):
    bearer = token(client)
    headers = auth(bearer)
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001"}).status_code == 200
    confirmation = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    order_id = client.post(
        "/api/orders", headers=headers, json={"confirmation_id": confirmation}
    ).json()["order_id"]
    assert client.post(f"/api/orders/{order_id}/cancel", headers=headers).json()["status"] == "CANCELLED"
    with main.connect() as db:
        db.execute("UPDATE orders SET next_status_at=0 WHERE id=?", (order_id,))
    tracked = client.get(f"/api/orders/{order_id}", headers=headers)
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "CANCELLED"


def test_order_simulator_advances_lifecycle(client):
    bearer = token(client)
    headers = auth(bearer)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001"})
    confirmation = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    order_id = client.post(
        "/api/orders", headers=headers, json={"confirmation_id": confirmation}
    ).json()["order_id"]
    expected_statuses = ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    for expected in expected_statuses:
        with main.connect() as db:
            db.execute("UPDATE orders SET next_status_at=0 WHERE id=?", (order_id,))
        tracked = client.get(f"/api/orders/{order_id}", headers=headers)
        assert tracked.status_code == 200
        assert tracked.json()["status"] == expected


def test_mcp_streamable_http_requires_bearer_and_initializes(client):
    request = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "contract-test", "version": "1.0"},
        },
    }
    no_auth = client.post("/mcp", json=request)
    assert no_auth.status_code == 401
    bearer = token(client)
    response = client.post(
        "/mcp",
        headers={
            **auth(bearer),
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json=request,
    )
    assert response.status_code == 200
    assert "2025-03-26" in response.text
    listed = client.post(
        "/mcp",
        headers={
            **auth(bearer),
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert listed.status_code == 200
    tools = listed.json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        "search_restaurants", "get_menu", "add_to_cart", "view_cart",
        "preview_order", "place_order", "track_order", "cancel_order",
    }
    place_tool = next(tool for tool in tools if tool["name"] == "place_order")
    assert "confirm_over_2000" in place_tool["inputSchema"]["properties"]
    assert place_tool["outputSchema"]["type"] == "object"
    menu = client.post(
        "/mcp",
        headers={
            **auth(bearer),
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "get_menu", "arguments": {"restaurant_id": "R001"}},
        },
    )
    assert menu.status_code == 200
    result = menu.json()["result"]
    assert result["structuredContent"]["result"][0]["id"] == "D0001"


def test_chat_clarifies_and_waits_for_confirmation(client):
    bearer = token(client)
    vague = client.post("/api/chat", headers=auth(bearer), json={"message": "something nice"}).json()
    assert vague["needs_clarification"] is True
    suggestion = client.post("/api/chat", headers=auth(bearer), json={"message": "spicy vegetarian dinner under 500"}).json()
    assert suggestion["awaiting_confirmation"] is True
    assert suggestion["cart"]["items"]
    assert suggestion["cart"]["total"] <= 500
    updated = client.post(
        "/api/chat", headers=auth(bearer),
        json={"message": "make it two", "session_id": suggestion["session_id"]},
    ).json()
    assert updated["awaiting_confirmation"] is True
    assert updated["cart"]["items"][0]["quantity"] == 2
    placed = client.post(
        "/api/chat", headers=auth(bearer),
        json={"message": "yes", "session_id": suggestion["session_id"]},
    )
    assert placed.status_code == 200
    assert placed.json()["order"]["status"] == "PLACED"
