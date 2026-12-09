from app.main import app


def test_health():
    with app.test_client() as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_version_matches_version_file():
    from pathlib import Path

    expected = Path("VERSION").read_text(encoding="utf-8").strip()
    with app.test_client() as client:
        response = client.get("/version")

    assert response.status_code == 200
    data = response.get_json()
    assert data["version"] == expected
    assert data["environment"] == "development"

def test_list_items():
    with app.test_client() as client:
        response = client.get("/items")

    assert response.status_code == 200
    assert len(response.get_json()) >= 1


def test_get_missing_item_returns_404():
    with app.test_client() as client:
        response = client.get("/items/9999")

    assert response.status_code == 404


def test_summary_totals_stock():
    with app.test_client() as client:
        items = client.get("/items").get_json()
        summary = client.get("/inventory/summary").get_json()

    assert summary["item_count"] == len(items)
    assert summary["total_stock"] == sum(item["stock"] for item in items)


def test_low_stock_uses_default_threshold():
    with app.test_client() as client:
        response = client.get("/inventory/low-stock")

    data = response.get_json()
    assert response.status_code == 200
    assert all(item["stock"] <= data["threshold"] for item in data["items"])


def test_low_stock_with_custom_threshold():
    with app.test_client() as client:
        response = client.get("/inventory/low-stock?threshold=10")

    data = response.get_json()
    assert response.status_code == 200
    assert data["threshold"] == 10
    assert sorted(item["name"] for item in data["items"]) == ["Router", "Switch"]


def test_low_stock_rejects_invalid_threshold():
    with app.test_client() as client:
        response = client.get("/inventory/low-stock?threshold=abc")

    assert response.status_code == 400


def test_low_stock_rejects_non_ascii_digits():
    # Regression test: "²" and "٣" pass str.isdigit() but are not valid thresholds.
    # "²" previously crashed the endpoint with a 500 error.
    with app.test_client() as client:
        for value in ["²", "٣"]:
            response = client.get("/inventory/low-stock", query_string={"threshold": value})

            assert response.status_code == 400, value
