"""Security and quality rules: FR-SEC-01 .. FR-SEC-04, NFR-SEC, NFR-MAIN-02."""

import re
import time
from pathlib import Path

import pytest

from helpers import (
    OTHER_EMAIL,
    OTHER_PASSWORD,
    add_to_cart,
    admin_login,
    csrf,
    login,
    place_order,
    post,
    text,
)

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


# --- FR-SEC-01 / NFR-SEC-03: CSRF -----------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "/cart/items/1",
        "/cart/items/1/update",
        "/cart/items/1/remove",
        "/checkout",
        "/signup",
        "/login",
        "/logout",
        "/forgot-password",
        "/account/edit",
        "/wishlist/items/1",
        "/wishlist/items/1/remove",
        "/admin/login",
        "/admin/logout",
        "/admin/products/new",
        "/admin/products/1/toggle",
        "/admin/products/1/delete",
        "/admin/categories",
        "/admin/customers/new",
        "/admin/customers/1/status",
        "/admin/customers/1/delete",
        "/admin/orders/1/status",
    ],
)
def test_post_without_csrf_token_is_rejected(client, url):
    client.get("/")
    response = client.post(url, data={})
    assert response.status_code == 400
    assert "could not be submitted" in text(response)


def test_post_with_wrong_csrf_token_is_rejected(client):
    client.get("/")
    response = client.post("/cart/items/1", data={"csrf_token": "not-the-token"})
    assert response.status_code == 400
    assert "Cart (0)" in text(client.get("/cart"))


def test_every_post_form_in_the_templates_carries_a_csrf_token():
    for template in TEMPLATES.rglob("*.html"):
        html = template.read_text(encoding="utf-8")
        for form in re.findall(r"<form\b.*?</form>", html, flags=re.S):
            if re.search(r'method="post"', form, flags=re.I):
                assert 'name="csrf_token"' in form, template.name


def test_csrf_token_changes_after_login(client):
    before = csrf(client)
    login(client)
    assert csrf(client) != before


# --- FR-SEC-03 / NFR-SEC-02: 30 minute inactivity timeout -----------------


def make_idle(client, minutes):
    with client.session_transaction() as session:
        session["last_activity"] = int(time.time()) - minutes * 60


def test_customer_is_logged_out_after_thirty_minutes_idle(client):
    login(client)
    make_idle(client, 31)
    response = client.get("/account")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert "logged out after 30 minutes of inactivity" in text(client.get("/login"))
    assert client.get("/account").status_code == 303


def test_customer_stays_logged_in_when_active(client):
    login(client)
    make_idle(client, 29)
    assert client.get("/account").status_code == 200
    # Activity resets the timer.
    make_idle(client, 29)
    assert client.get("/account").status_code == 200


def test_admin_is_logged_out_after_thirty_minutes_idle(client):
    admin_login(client)
    make_idle(client, 31)
    response = client.get("/admin")
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


def test_saved_cart_survives_a_session_timeout(client):
    login(client)
    add_to_cart(client, 1)
    make_idle(client, 45)
    client.get("/cart")
    login(client)
    assert "Cart (1)" in text(client.get("/cart"))


# --- FR-SEC-04 / NFR-SEC-04: private data ---------------------------------


def test_customer_cannot_open_another_customers_order(client, other_client):
    login(client)
    add_to_cart(client, 1)
    place_order(client)

    login(other_client, OTHER_EMAIL, OTHER_PASSWORD)
    for url in ("/account/orders/1", "/orders/1/confirmation"):
        response = other_client.get(url)
        assert response.status_code == 403
        assert "Access denied" in text(response)
        assert "Test Product" not in text(response)


def test_guest_cannot_open_customer_pages(client):
    for url in ("/account", "/account/edit", "/account/orders", "/account/orders/1", "/wishlist"):
        response = client.get(url)
        assert response.status_code == 303
        assert response.headers["location"].startswith("/login")


def test_guest_cannot_post_profile_changes(client):
    response = post(client, "/account/edit", {"full_name": "Intruder"})
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_session_cookie_is_http_only(client):
    response = client.get("/")
    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_user_text_is_escaped_in_pages(client):
    add_to_cart(client, 1)
    response = place_order(client, name="<script>alert(1)</script>")
    html = text(response)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# --- NFR-MAIN-02: links are generated with url_for ------------------------


def test_templates_do_not_hard_code_internal_links():
    for template in TEMPLATES.rglob("*.html"):
        html = template.read_text(encoding="utf-8")
        hard_coded = re.findall(r'(?:href|action|src)="/[^"]*"', html)
        assert not hard_coded, f"{template.name}: {hard_coded}"


def test_every_page_template_uses_the_shared_base_layout():
    for template in TEMPLATES.rglob("*.html"):
        if template.name.startswith("_") or template.name == "base.html":
            continue
        assert '{% extends "base.html" %}' in template.read_text(encoding="utf-8"), (
            template.name
        )
