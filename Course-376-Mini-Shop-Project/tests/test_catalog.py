"""Catalog: FR-CAT-01 .. FR-CAT-06, NFR-PERF-01, NFR-PERF-02."""

import time

from mini_shop.models import Category, Product

from helpers import text


def names_in_order(response, *names):
    """The given product names, sorted by where they appear on the page."""
    html = text(response)
    return sorted(names, key=html.index)


def test_catalog_shows_active_products_with_price_and_category(client):
    html = text(client.get("/"))
    assert "Test Product" in html and "$10.00" in html
    assert "Blue Mug" in html and "$5.50" in html
    assert "Kitchen" in html


def test_catalog_hides_inactive_products(client):
    assert "Hidden Lamp" not in text(client.get("/"))


def test_product_detail_page(client):
    response = client.get("/products/2")
    assert response.status_code == 200
    html = text(response)
    assert "Blue Mug" in html
    assert "Ceramic cup for coffee" in html
    assert "$5.50" in html
    assert "Add to cart" in html and "Add to wishlist" in html


def test_inactive_product_detail_says_no_longer_available(client):
    response = client.get("/products/4")
    assert response.status_code == 404
    assert "no longer available" in text(response)
    assert "Hidden Lamp" not in text(response)


def test_unknown_product_is_not_found(client):
    assert client.get("/products/999").status_code == 404


def test_search_matches_product_name(client):
    html = text(client.get("/?q=mug"))
    assert "Blue Mug" in html
    assert "Test Product" not in html


def test_search_matches_description_and_ignores_case(client):
    html = text(client.get("/?q=STRIPED"))
    assert "Zebra Notebook" in html
    assert "Blue Mug" not in html


def test_search_never_returns_inactive_products(client):
    assert "Hidden Lamp" not in text(client.get("/?q=lamp"))


def test_search_without_matches_shows_message(client):
    response = client.get("/?q=doesnotexist")
    assert response.status_code == 200
    assert "No products match your search" in text(response)


def test_search_treats_wildcard_characters_as_plain_text(client):
    html = text(client.get("/?q=%25"))
    assert "No products match your search" in html
    assert "Test Product" not in html


def test_category_filter(client):
    html = text(client.get("/?category=2"))
    assert "Blue Mug" in html
    assert "Test Product" not in html
    assert "Zebra Notebook" not in html


def test_sort_by_price(client):
    names = ("Test Product", "Blue Mug", "Zebra Notebook")
    ascending = names_in_order(client.get("/?sort=price_asc"), *names)
    assert ascending == ["Blue Mug", "Zebra Notebook", "Test Product"]
    descending = names_in_order(client.get("/?sort=price_desc"), *names)
    assert descending == ["Test Product", "Zebra Notebook", "Blue Mug"]


def test_sort_by_name(client):
    names = ("Test Product", "Blue Mug", "Zebra Notebook")
    ascending = names_in_order(client.get("/?sort=name_asc"), *names)
    assert ascending == ["Blue Mug", "Test Product", "Zebra Notebook"]
    descending = names_in_order(client.get("/?sort=name_desc"), *names)
    assert descending == ["Zebra Notebook", "Test Product", "Blue Mug"]


def test_unknown_sort_falls_back_to_default(client):
    assert client.get("/?sort=drop-table").status_code == 200


def test_search_filter_and_sort_work_together(client):
    # "e" matches all three active products; category 1 keeps two of them.
    response = client.get("/?q=e&category=1&sort=price_asc")
    html = text(response)
    assert "Blue Mug" not in html
    assert names_in_order(response, "Test Product", "Zebra Notebook") == [
        "Zebra Notebook",
        "Test Product",
    ]


def test_search_is_fast_with_one_thousand_products(client, database_factory):
    """NFR-PERF-02: results within 0.5 seconds for 1,000 products."""
    with database_factory() as database:
        category = database.get(Category, 1)
        database.add_all(
            Product(
                name=f"Bulk Item {number}",
                description="needle" if number % 100 == 0 else "filler text",
                price="1.00",
                category=category,
            )
            for number in range(1000)
        )
        database.commit()

    started = time.perf_counter()
    response = client.get("/?q=needle")
    elapsed = time.perf_counter() - started
    assert response.status_code == 200
    assert "10 products" in text(response)
    assert elapsed < 0.5

    started = time.perf_counter()
    assert client.get("/").status_code == 200
    assert time.perf_counter() - started < 2.0  # NFR-PERF-01
