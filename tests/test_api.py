"""End-to-end FastAPI integration tests."""

from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)


def test_health_and_metadata_and_frontend():
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["catalog_size"] >= 70

    r_meta = client.get("/api/metadata")
    assert r_meta.status_code == 200
    assert "skincare_goals" in r_meta.json()

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "MySelfCare" in r_html.text


def test_generate_and_rebalance_api_flow():
    payload = {
        "domains": ["skincare", "haircare"],
        "skin_type": "acne_prone",
        "hair_type": "wavy",
        "hair_traits": ["oily_scalp"],
        "skincare_goals": ["acne_control", "oil_control"],
        "haircare_goals": ["dandruff_control"],
        "avoidances": ["fragrance_sensitive"],
        "concerns_text": "breakouts around jaw and flaky scalp",
        "budget_usd": 85.0,
        "owned_products": [{"custom_name": "CeraVe Foaming Facial Cleanser"}],
        "ai_mode": "local",
    }
    r_gen = client.post("/api/routine/generate", json=payload)
    assert r_gen.status_code == 200
    data = r_gen.json()
    assert data["total_new_spend_usd"] <= 85.0
    assert len(data["tool_trace"]) >= 4
    assert any(s["status"] == "owned" and s["slot"] == "cleanser" for s in data["steps"])

    # Now rebalance to tighter budget $40
    rebal_payload = {
        "profile": payload,
        "new_budget_usd": 40.0,
        "previous_steps": data["steps"],
    }
    r_reb = client.post("/api/routine/rebalance", json=rebal_payload)
    assert r_reb.status_code == 200
    reb_data = r_reb.json()
    assert reb_data["total_new_spend_usd"] <= 40.0
    assert len(reb_data["budget_diff"]) > 0


def test_interface_files_are_revalidated_by_the_browser():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    for path in ("/", "/static/app.js", "/static/styles.css", "/static/search.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_db_synced_product_search_endpoint(tmp_path, monkeypatch):
    from app.storage import LocalStore

    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "search.db"), raising=False)
    ws_headers = {"X-Workspace-Id": "ws-search-sync-test"}

    # Generate a routine + add a catalog item and a custom product to the SQLite shelf
    r_gen = client.post(
        "/api/routine/generate",
        headers=ws_headers,
        json={"domains": ["skincare"], "budget_usd": 60, "currency": "KZT", "ai_mode": "local"},
    )
    assert r_gen.status_code == 200
    steps = r_gen.json()["steps"]
    planned_pid = next(s["product_id"] for s in steps if s.get("product_id"))

    r_add = client.post(
        "/api/shelf",
        headers=ws_headers,
        json={"product_id": planned_pid, "status": "using", "in_active_routine": True},
    )
    assert r_add.status_code == 200

    r_custom = client.post(
        "/api/shelf",
        headers=ws_headers,
        json={
            "name": "My Special Custom Serum 999",
            "domain": "skincare",
            "category": "serum_treatment",
            "status": "using",
            "in_active_routine": True,
            "confirmed_manual": True,
        },
    )
    assert r_custom.status_code == 200

    # 1. Domain-filtered search synced with SQLite DB
    r_search = client.get("/api/products/search?domain=skincare&limit=100", headers=ws_headers)
    assert r_search.status_code == 200
    body = r_search.json()
    assert body["synced_with_db"] is True
    assert body["domain_counts"]["skincare"] >= 1
    matched_planned = next((p for p in body["products"] if p["id"] == planned_pid), None)
    assert matched_planned is not None
    assert matched_planned["shelf_status"] == "using"
    assert matched_planned["in_routine"] is True

    # 2. Custom user product stored only in SQLite appears in query search
    r_custom_q = client.get("/api/products/search?q=Special+Custom+Serum+999", headers=ws_headers)
    assert r_custom_q.status_code == 200
    custom_hits = r_custom_q.json()["products"]
    assert len(custom_hits) == 1
    assert custom_hits[0]["source"] == "custom_shelf"
    assert custom_hits[0]["shelf_status"] == "using"

    # 3. shelf_only filter returns only items persisted in user's SQLite shelf
    r_shelf = client.get("/api/products/search?shelf_only=true", headers=ws_headers)
    assert r_shelf.status_code == 200
    shelf_ids = {p["id"] for p in r_shelf.json()["products"]}
    assert planned_pid in shelf_ids
    assert all(p["shelf_status"] in ("using", "wishlist") for p in r_shelf.json()["products"])
