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


def test_eval_token_and_profile(client):
    bearer = token(client, diet="jain", allergens=["peanut"], city="Pune", budget=400)
    profile = client.get("/api/profile", headers=auth(bearer)).json()
    assert profile["diet"] == "jain"
    assert profile["allergens"] == ["peanut"]
    assert profile["budget"] == 400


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
