"""Small helpers shared by the test files."""

import re
from datetime import date

APPROVED_CARD = "4242 4242 4242 4242"
DECLINED_CARD = "4000 0000 0000 0002"

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "test-password"
CUSTOMER_EMAIL = "pat@example.com"
CUSTOMER_PASSWORD = "pat-password-1"
OTHER_EMAIL = "sam@example.com"
OTHER_PASSWORD = "sam-password-1"


def text(response):
    return response.get_data(as_text=True)


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', text(response))
    assert match is not None
    return match.group(1)


def csrf(client):
    """The CSRF token of the client's current session."""
    client.get("/api/health")
    with client.session_transaction() as session:
        return session["csrf_token"]


def post(client, url, data=None, **kwargs):
    """POST a form with a valid CSRF token."""
    form = dict(data or {})
    form.setdefault("csrf_token", csrf(client))
    return client.post(url, data=form, **kwargs)


def login(client, email=CUSTOMER_EMAIL, password=CUSTOMER_PASSWORD, **kwargs):
    return post(client, "/login", {"email": email, "password": password}, **kwargs)


def logout(client):
    return post(client, "/logout")


def admin_login(client, password=ADMIN_PASSWORD):
    return post(
        client, "/admin/login", {"username": ADMIN_USERNAME, "password": password}
    )


def add_to_cart(client, product_id=1, quantity=None):
    data = {} if quantity is None else {"quantity": quantity}
    return post(client, f"/cart/items/{product_id}", data)


def future_expiry():
    return f"12/{(date.today().year + 2) % 100:02d}"


def checkout_data(**changes):
    data = {
        "name": "Student Tester",
        "email": "student@example.edu",
        "address": "100 College Avenue, Dearborn",
        "card_number": APPROVED_CARD,
        "card_expiry": future_expiry(),
        "card_cvv": "123",
    }
    data.update(changes)
    return data


def checkout_token_from(response):
    match = re.search(r'name="checkout_token" value="([^"]+)"', text(response))
    assert match is not None
    return match.group(1)


def place_order(client, follow_redirects=True, **changes):
    """Open the checkout page and submit it. Returns the response."""
    page = client.get("/checkout")
    assert page.status_code == 200
    data = checkout_data(**changes)
    data["checkout_token"] = checkout_token_from(page)
    return post(client, "/checkout", data, follow_redirects=follow_redirects)
