"""Checkout and orders: FR-ORD-01 .. FR-ORD-06, NFR-DATA-01."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from mini_shop.models import CartItem, Order, Product

from helpers import (
    DECLINED_CARD,
    add_to_cart,
    checkout_data,
    checkout_token_from,
    login,
    place_order,
    post,
    text,
)


def order_count(database_factory):
    with database_factory() as database:
        return database.scalar(select(func.count(Order.id)))


def test_guest_checkout_creates_order_and_clears_cart(client, database_factory):
    add_to_cart(client, 1, quantity=2)
    add_to_cart(client, 2)
    response = place_order(client)
    html = text(response)
    assert response.status_code == 200
    assert "Order received" in html

    with database_factory() as database:
        order = database.scalar(select(Order))
        assert order.status == "Placed"
        assert order.customer_id is None
        assert order.total == Decimal("25.50")
        lines = {item.product_name: (item.quantity, item.price_at_purchase) for item in order.items}
    assert lines == {
        "Test Product": (2, Decimal("10.00")),
        "Blue Mug": (1, Decimal("5.50")),
    }
    assert "Your cart is empty." in text(client.get("/cart"))


def test_confirmation_shows_receipt(client):
    add_to_cart(client, 1, quantity=2)
    html = text(place_order(client))
    for expected in (
        "#1",
        "Student Tester",
        "student@example.edu",
        "100 College Avenue, Dearborn",
        "Test Product",
        "$10.00",
        "$20.00",
        "Continue Shopping",
    ):
        assert expected in html


def test_customer_checkout_links_order_and_clears_saved_cart(client, database_factory):
    login(client)
    add_to_cart(client, 3)
    page = text(client.get("/checkout"))
    assert "Pat Customer" in page and "pat@example.com" in page  # prefilled

    html = text(place_order(client, name="Pat Customer", email="pat@example.com"))
    assert "Order received" in html and "View Orders" in html
    with database_factory() as database:
        assert database.scalar(select(Order)).customer_id == 1
        assert database.scalar(select(func.count(CartItem.id))) == 0


def test_checkout_with_empty_cart_goes_back_to_cart(client):
    response = client.get("/checkout")
    assert response.status_code == 303
    assert response.headers["location"] == "/cart"


def test_invalid_fields_show_a_message_next_to_each_field(client, database_factory):
    add_to_cart(client, 1)
    response = place_order(
        client,
        name="",
        email="not-an-email",
        address="short",
        card_number="1234",
        card_expiry="13/99",
        card_cvv="1",
    )
    html = text(response)
    assert response.status_code == 422
    for message in (
        "Name is required.",
        "Enter a valid email address, like name@example.com.",
        "Delivery address must be at least 10 characters.",
        "Enter a card number with 13 to 19 digits.",
        "Enter the expiry date as MM/YY.",
        "Enter the 3 or 4 digit security code.",
    ):
        assert message in html
    assert html.count("is-invalid") == 6
    assert order_count(database_factory) == 0


def test_failed_checkout_keeps_cart_and_typed_values(client):
    add_to_cart(client, 1, quantity=3)
    response = place_order(client, email="wrong", name="Jordan Typed")
    html = text(response)
    assert response.status_code == 422
    assert 'value="Jordan Typed"' in html
    assert "100 College Avenue, Dearborn" in html
    assert "Cart (3)" in html
    assert "Test Product" in html


def test_security_code_is_never_sent_back(client):
    add_to_cart(client, 1)
    html = text(place_order(client, email="wrong", card_cvv="987"))
    assert "987" not in html


def test_expired_card_is_rejected(client, database_factory):
    add_to_cart(client, 1)
    response = place_order(client, card_expiry="01/20")
    assert response.status_code == 422
    assert "This card has expired." in text(response)
    assert order_count(database_factory) == 0


def test_declined_payment_keeps_cart(client, database_factory):
    add_to_cart(client, 1)
    response = place_order(client, card_number=DECLINED_CARD)
    assert response.status_code == 402
    assert "The mock payment was declined." in text(response)
    assert "Cart (1)" in text(response)
    assert order_count(database_factory) == 0


def test_real_card_numbers_are_refused(client, database_factory):
    add_to_cart(client, 1)
    response = place_order(client, card_number="4111 1111 1111 1111")
    assert response.status_code == 402
    assert "real cards are not accepted" in text(response)
    assert order_count(database_factory) == 0


def test_card_details_are_not_stored(client, database_factory):
    add_to_cart(client, 1)
    place_order(client)
    with database_factory() as database:
        order = database.scalar(select(Order))
        stored = " ".join(str(value) for value in vars(order).values())
    assert "4242" not in stored


def test_submitting_the_same_form_twice_creates_one_order(client, database_factory):
    add_to_cart(client, 1)
    page = client.get("/checkout")
    data = checkout_data(checkout_token=checkout_token_from(page))

    first = post(client, "/checkout", data)
    second = post(client, "/checkout", data)  # double click or refresh
    assert first.status_code == second.status_code == 303
    assert first.headers["location"] == second.headers["location"]
    assert order_count(database_factory) == 1


def test_stale_checkout_form_does_not_create_an_order(client, database_factory):
    add_to_cart(client, 1)
    client.get("/checkout")
    data = checkout_data(checkout_token="made-up-token")
    response = post(client, "/checkout", data)
    assert response.status_code == 303
    assert response.headers["location"] == "/checkout"
    assert order_count(database_factory) == 0


def test_order_keeps_price_and_name_after_product_changes(client, database_factory):
    add_to_cart(client, 1)
    place_order(client)
    with database_factory() as database:
        product = database.get(Product, 1)
        product.price = Decimal("99.99")
        product.name = "Renamed Product"
        database.commit()
    html = text(client.get("/orders/1/confirmation"))
    assert "Test Product" in html and "$10.00" in html
    assert "Renamed Product" not in html and "$99.99" not in html


def test_product_hidden_during_checkout_asks_shopper_to_review(
    client, database_factory
):
    add_to_cart(client, 1)
    add_to_cart(client, 2)
    page = client.get("/checkout")
    with database_factory() as database:
        database.get(Product, 2).is_active = False
        database.commit()
    data = checkout_data(checkout_token=checkout_token_from(page))
    response = post(client, "/checkout", data)
    assert response.status_code == 409
    assert "Blue Mug is no longer available" in text(response)
    assert order_count(database_factory) == 0


def test_database_failure_rolls_back_and_keeps_cart(
    client, database_factory, monkeypatch
):
    """NFR-DATA-01: no partial order is saved, and the cart is retained."""
    login(client)
    add_to_cart(client, 1, quantity=2)
    page = client.get("/checkout")
    data = checkout_data(checkout_token=checkout_token_from(page))

    real_commit = Session.commit

    def failing_commit(self):
        if any(isinstance(item, Order) for item in self.new):
            raise OperationalError("INSERT", {}, Exception("database is down"))
        return real_commit(self)

    monkeypatch.setattr(Session, "commit", failing_commit)
    response = post(client, "/checkout", data)
    monkeypatch.setattr(Session, "commit", real_commit)

    assert response.status_code == 500
    assert "We could not place your order. Your cart has been kept" in text(response)
    assert order_count(database_factory) == 0
    with database_factory() as database:
        item = database.scalar(select(CartItem))
        assert item.product_id == 1 and item.quantity == 2


def test_guest_order_is_not_visible_from_another_browser(client, other_client):
    add_to_cart(client, 1)
    place_order(client)
    assert client.get("/orders/1/confirmation").status_code == 200
    response = other_client.get("/orders/1/confirmation")
    assert response.status_code == 403
    assert "Access denied" in text(response)
