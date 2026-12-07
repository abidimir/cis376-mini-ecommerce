"""Shopping cart: FR-CART-01 .. FR-CART-08."""

from sqlalchemy import select

from mini_shop.models import Cart, CartItem, Product

from helpers import add_to_cart, login, logout, post, text


def test_guest_can_add_product(client):
    response = add_to_cart(client, 1)
    assert response.status_code == 303
    html = text(client.get("/cart"))
    assert "Test Product" in html
    assert "Cart (1)" in html


def test_adding_the_same_product_increases_quantity(client):
    add_to_cart(client, 1)
    add_to_cart(client, 1, quantity=2)
    html = text(client.get("/cart"))
    assert "Cart (3)" in html
    assert "$30.00" in html


def test_cart_shows_line_totals_and_grand_total(client):
    add_to_cart(client, 1, quantity=2)  # 2 x $10.00
    add_to_cart(client, 2, quantity=3)  # 3 x $5.50
    html = text(client.get("/cart"))
    assert "$20.00" in html
    assert "$16.50" in html
    assert "$36.50" in html


def test_update_quantity_recalculates_totals(client):
    add_to_cart(client, 1)
    response = post(client, "/cart/items/1/update", {"quantity": "4"}, follow_redirects=True)
    html = text(response)
    assert "Cart quantity updated." in html
    assert "Cart (4)" in html
    assert "$40.00" in html


def test_invalid_quantity_is_rejected(client):
    add_to_cart(client, 1)
    for bad_value in ("0", "-2", "abc", "100", ""):
        response = post(
            client, "/cart/items/1/update", {"quantity": bad_value}, follow_redirects=True
        )
        assert "Enter a quantity between 1 and 99." in text(response)
    assert "Cart (1)" in text(client.get("/cart"))


def test_remove_item(client):
    add_to_cart(client, 1)
    add_to_cart(client, 2)
    client.get("/cart")  # shows the "added" messages so they are not repeated
    response = post(client, "/cart/items/1/remove", follow_redirects=True)
    html = text(response)
    assert "Item removed from the cart." in html
    assert "Test Product" not in html
    assert "Blue Mug" in html


def test_inactive_product_cannot_be_added(client):
    response = add_to_cart(client, 4)
    assert response.status_code == 303
    html = text(client.get("/cart"))
    assert "no longer available" in html
    assert "Your cart is empty." in html


def test_unknown_product_cannot_be_added(client):
    add_to_cart(client, 999)
    assert "Your cart is empty." in text(client.get("/cart"))


def test_guest_cart_survives_browsing(client):
    add_to_cart(client, 1)
    client.get("/")
    client.get("/products/2")
    assert "Cart (1)" in text(client.get("/cart"))


def test_customer_cart_is_saved_in_the_database(client, database_factory):
    login(client)
    add_to_cart(client, 2, quantity=2)
    with database_factory() as database:
        item = database.scalar(select(CartItem))
        assert item.product_id == 2 and item.quantity == 2
    with client.session_transaction() as session:
        assert "cart" not in session or session["cart"] == {}


def test_customer_cart_persists_after_logout_and_on_another_device(
    client, other_client
):
    login(client)
    add_to_cart(client, 1, quantity=2)
    logout(client)
    assert "Your cart is empty." in text(client.get("/cart"))

    login(other_client)  # a different browser, same account
    html = text(other_client.get("/cart"))
    assert "Test Product" in html
    assert "Cart (2)" in html


def test_guest_cart_is_merged_into_saved_cart_on_login(client, database_factory):
    login(client)
    add_to_cart(client, 1, quantity=1)
    logout(client)

    add_to_cart(client, 1, quantity=2)  # same product as the saved cart
    add_to_cart(client, 2, quantity=1)  # a new product
    login(client)

    with database_factory() as database:
        cart = database.scalar(select(Cart))
        quantities = {item.product_id: item.quantity for item in cart.items}
    assert quantities == {1: 3, 2: 1}
    with client.session_transaction() as session:
        assert not session.get("cart")
    assert "Cart (4)" in text(client.get("/cart"))


def test_carts_are_private_to_each_customer(client, other_client):
    login(client)
    add_to_cart(client, 1)
    login(other_client, "sam@example.com", "sam-password-1")
    assert "Your cart is empty." in text(other_client.get("/cart"))


def test_hidden_products_are_removed_before_checkout(client, database_factory):
    add_to_cart(client, 1)
    add_to_cart(client, 2)
    with database_factory() as database:
        database.get(Product, 2).is_active = False
        database.commit()

    response = client.get("/checkout")
    html = text(response)
    assert response.status_code == 200
    assert "Blue Mug is no longer available and has been removed from your cart." in html
    assert "$10.00" in html
    assert "Cart (1)" in html


def test_checkout_with_only_hidden_products_returns_to_the_store(
    client, database_factory
):
    add_to_cart(client, 2)
    with database_factory() as database:
        database.get(Product, 2).is_active = False
        database.commit()
    response = client.get("/checkout")
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_hidden_products_are_removed_from_a_saved_cart(client, database_factory):
    login(client)
    add_to_cart(client, 1)
    add_to_cart(client, 3)
    with database_factory() as database:
        database.get(Product, 3).is_active = False
        database.commit()
    html = text(client.get("/cart"))
    assert "Zebra Notebook is no longer available" in html
    with database_factory() as database:
        assert [item.product_id for item in database.scalars(select(CartItem))] == [1]
