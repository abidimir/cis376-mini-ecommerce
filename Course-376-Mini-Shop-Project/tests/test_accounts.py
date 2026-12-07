"""Customer accounts: FR-ACC-01 .. FR-ACC-09."""

import re

from sqlalchemy import select

import mini_shop.main as main_module
from mini_shop.models import Customer

from helpers import (
    CUSTOMER_EMAIL,
    CUSTOMER_PASSWORD,
    OTHER_EMAIL,
    OTHER_PASSWORD,
    add_to_cart,
    login,
    logout,
    place_order,
    post,
    text,
)

SIGNUP = {
    "full_name": "Riley New",
    "email": "riley@example.com",
    "shipping_address": "22 Campus Drive, Dearborn, MI",
    "password": "riley-password-1",
}


def test_signup_creates_account_and_returns_to_login(client, database_factory):
    response = post(client, "/signup", SIGNUP)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert "Your account was created. Please log in." in text(client.get("/login"))

    with database_factory() as database:
        customer = database.scalar(
            select(Customer).where(Customer.email == "riley@example.com")
        )
        assert customer.full_name == "Riley New"
        assert customer.shipping_address == "22 Campus Drive, Dearborn, MI"
        assert customer.status == "active"
        # NFR-SEC-01: only an Argon2 hash is stored, never the password.
        assert customer.password_hash.startswith("$argon2")
        assert SIGNUP["password"] not in customer.password_hash

    assert login(client, "riley@example.com", "riley-password-1").status_code == 303


def test_signup_rejects_duplicate_email(client, database_factory):
    response = post(client, "/signup", dict(SIGNUP, email="PAT@example.com"))
    assert response.status_code == 409
    assert "An account with this email already exists." in text(response)
    with database_factory() as database:
        assert len(database.scalars(select(Customer)).all()) == 2


def test_signup_validation_messages_appear_next_to_fields(client):
    response = post(
        client,
        "/signup",
        {"full_name": "", "email": "nope", "shipping_address": "x", "password": "short"},
    )
    html = text(response)
    assert response.status_code == 422
    assert "Full name is required." in html
    assert "Enter a valid email address, like name@example.com." in html
    assert "Shipping address must be at least 10 characters." in html
    assert "Password must be at least 8 characters." in html
    assert html.count("is-invalid") == 4
    assert "short" not in html  # the password is never sent back


def test_login_and_logout(client):
    response = login(client, follow_redirects=True)
    html = text(response)
    assert "Welcome back, Pat Customer!" in html
    assert "Hello, Pat Customer" in html
    assert "Logout" in html

    html = text(post(client, "/logout", follow_redirects=True))
    assert "You have been logged out." in html
    assert "Login" in html and "Hello, Pat Customer" not in html


def test_login_with_wrong_password_fails(client):
    response = login(client, password="wrong-password")
    assert response.status_code == 401
    assert "Invalid email or password." in text(response)
    assert client.get("/account").status_code == 303


def test_login_with_unknown_email_gives_the_same_message(client):
    response = login(client, email="nobody@example.com")
    assert response.status_code == 401
    assert "Invalid email or password." in text(response)


def test_login_with_missing_fields(client):
    response = login(client, email="", password="")
    assert response.status_code == 422
    assert "Enter your email and password." in text(response)


def test_login_returns_to_the_page_that_needed_it(client):
    response = client.get("/account/orders")
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/account/orders"
    response = post(
        client,
        "/login",
        {"email": CUSTOMER_EMAIL, "password": CUSTOMER_PASSWORD, "next": "/account/orders"},
    )
    assert response.headers["location"] == "/account/orders"


def test_login_never_redirects_to_another_site(client):
    response = post(
        client,
        "/login",
        {"email": CUSTOMER_EMAIL, "password": CUSTOMER_PASSWORD, "next": "https://evil.example/"},
    )
    assert response.headers["location"] == "/"


def test_customer_login_form_also_recognises_the_administrator(client):
    response = post(client, "/login", {"email": "admin", "password": "test-password"})
    assert response.status_code == 303
    assert response.headers["location"] == "/admin"


def test_profile_requires_login(client):
    response = client.get("/account")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_view_profile(client):
    login(client)
    html = text(client.get("/account"))
    assert "Pat Customer" in html
    assert CUSTOMER_EMAIL in html
    assert "1 Main Street, Dearborn, MI" in html


def test_update_profile(client, database_factory):
    login(client)
    response = post(
        client,
        "/account/edit",
        {
            "full_name": "Pat Renamed",
            "email": "pat.new@example.com",
            "shipping_address": "500 New Street, Ann Arbor, MI",
        },
        follow_redirects=True,
    )
    html = text(response)
    assert "Your profile was updated." in html
    assert "Pat Renamed" in html and "500 New Street, Ann Arbor, MI" in html
    with database_factory() as database:
        assert database.get(Customer, 1).email == "pat.new@example.com"


def test_update_profile_rejects_invalid_values_and_keeps_them_on_screen(client):
    login(client)
    response = post(
        client,
        "/account/edit",
        {"full_name": "P", "email": "bad", "shipping_address": "tiny"},
    )
    html = text(response)
    assert response.status_code == 422
    assert "Full name must be at least 2 characters." in html
    assert "Enter a valid email address, like name@example.com." in html
    assert 'value="bad"' in html


def test_update_profile_rejects_another_customers_email(client, database_factory):
    login(client)
    response = post(
        client,
        "/account/edit",
        {
            "full_name": "Pat Customer",
            "email": OTHER_EMAIL,
            "shipping_address": "1 Main Street, Dearborn, MI",
        },
    )
    assert response.status_code == 422
    assert "Another account already uses this email." in text(response)
    with database_factory() as database:
        assert database.get(Customer, 1).email == CUSTOMER_EMAIL


def reset_link_for(client, email, monkeypatch):
    monkeypatch.setitem(main_module.app.config, "SHOW_RESET_LINKS", True)
    html = text(post(client, "/forgot-password", {"email": email}))
    match = re.search(r'href="http://localhost(/reset-password/[^"]+)"', html)
    return html, match.group(1) if match else None


def test_password_reset_changes_the_password(client, monkeypatch):
    html, link = reset_link_for(client, CUSTOMER_EMAIL, monkeypatch)
    assert "we have sent a link" in html
    assert link is not None
    assert client.get(link).status_code == 200

    response = post(
        client,
        link,
        {"password": "brand-new-password", "confirm_password": "brand-new-password"},
        follow_redirects=True,
    )
    assert "Your password was changed. Please log in." in text(response)
    assert login(client, password=CUSTOMER_PASSWORD).status_code == 401
    assert login(client, password="brand-new-password").status_code == 303

    # The link stops working once the password has changed.
    logout(client)
    response = client.get(link)
    assert response.status_code == 303
    assert response.headers["location"] == "/forgot-password"


def test_password_reset_checks_the_new_password(client, monkeypatch):
    _, link = reset_link_for(client, CUSTOMER_EMAIL, monkeypatch)
    response = post(client, link, {"password": "short", "confirm_password": "short"})
    assert response.status_code == 422
    assert "Password must be at least 8 characters." in text(response)

    response = post(
        client, link, {"password": "long-enough-1", "confirm_password": "different-1"}
    )
    assert response.status_code == 422
    assert "The two passwords do not match." in text(response)
    assert login(client).status_code == 303  # the old password still works


def test_password_reset_does_not_reveal_unknown_emails(client, monkeypatch):
    html, link = reset_link_for(client, "nobody@example.com", monkeypatch)
    assert "we have sent a link" in html
    assert link is None


def test_reset_link_is_only_shown_in_demo_mode(client):
    html = text(post(client, "/forgot-password", {"email": CUSTOMER_EMAIL}))
    assert "we have sent a link" in html
    assert "/reset-password/" not in html


def test_invalid_reset_link_is_rejected(client):
    response = client.get("/reset-password/not-a-real-token")
    assert response.status_code == 303
    assert response.headers["location"] == "/forgot-password"


def test_order_history_lists_only_my_orders(client, other_client):
    login(client)
    add_to_cart(client, 1, quantity=2)
    place_order(client)
    html = text(client.get("/account/orders"))
    assert "#1" in html and "$20.00" in html and "Placed" in html

    login(other_client, OTHER_EMAIL, OTHER_PASSWORD)
    assert "You have not placed any orders yet." in text(other_client.get("/account/orders"))


def test_order_detail_shows_items(client):
    login(client)
    add_to_cart(client, 2, quantity=2)
    place_order(client)
    html = text(client.get("/account/orders/1"))
    assert "Order #1" in html
    assert "Blue Mug" in html and "$5.50" in html and "$11.00" in html
    assert "Placed" in html


def test_guest_orders_do_not_appear_in_order_history(client):
    add_to_cart(client, 1)
    place_order(client)
    login(client)
    assert "You have not placed any orders yet." in text(client.get("/account/orders"))
    assert client.get("/account/orders/1").status_code == 403
