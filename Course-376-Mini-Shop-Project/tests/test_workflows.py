"""System / end-to-end tests: complete workflows through the application,
the way a customer or the administrator would use it (Assignment 4, Task 5B)."""

from sqlalchemy import select

from mini_shop.models import Customer, Order

from helpers import (
    add_to_cart,
    admin_login,
    login,
    logout,
    place_order,
    post,
    text,
)

EMAIL = "jordan@example.com"
PASSWORD = "jordan-password-1"


def register(client):
    return post(
        client,
        "/signup",
        {
            "full_name": "Jordan Workflow",
            "email": EMAIL,
            "shipping_address": "310 Workflow Street, Dearborn, MI",
            "password": PASSWORD,
        },
        follow_redirects=True,
    )


def test_workflow_register_log_in_update_profile_and_log_out(client):
    """WF-01: customer registration, login, profile and logout."""
    assert "Sign Up" in text(client.get("/"))
    page = register(client)
    assert "Your account was created. Please log in." in text(page)
    assert "<h1" in text(page) and "Login" in text(page)

    home = login(client, EMAIL, PASSWORD, follow_redirects=True)
    assert "Welcome back, Jordan Workflow!" in text(home)

    profile = text(client.get("/account"))
    assert EMAIL in profile and "310 Workflow Street, Dearborn, MI" in profile

    updated = post(
        client,
        "/account/edit",
        {
            "full_name": "Jordan Updated",
            "email": EMAIL,
            "shipping_address": "99 Moved Avenue, Dearborn, MI",
        },
        follow_redirects=True,
    )
    assert "Jordan Updated" in text(updated) and "99 Moved Avenue" in text(updated)

    assert "You have been logged out." in text(
        post(client, "/logout", follow_redirects=True)
    )
    assert client.get("/account").status_code == 303


def test_workflow_browse_search_filter_sort_and_open_a_product(client):
    """WF-02: browse, search, filter and sort the catalog."""
    catalog = text(client.get("/"))
    assert all(name in catalog for name in ("Test Product", "Blue Mug", "Zebra Notebook"))

    searched = text(client.get("/?q=notebook"))
    assert "Zebra Notebook" in searched and "Blue Mug" not in searched

    filtered = text(client.get("/?category=1&sort=price_desc"))
    assert "Blue Mug" not in filtered
    assert filtered.index("Test Product") < filtered.index("Zebra Notebook")

    combined = text(client.get("/?q=e&category=1&sort=name_desc"))
    assert combined.index("Zebra Notebook") < combined.index("Test Product")

    assert "No products match your search" in text(client.get("/?q=unicorn"))

    detail = text(client.get("/products/3"))
    assert "Zebra Notebook" in detail and "Striped paper pages" in detail and "$7.25" in detail


def test_workflow_add_update_and_remove_cart_items(client):
    """WF-03: add, update and remove shopping-cart items."""
    add_to_cart(client, 1)
    add_to_cart(client, 2, quantity=2)
    cart = text(client.get("/cart"))
    assert "Cart (3)" in cart and "$21.00" in cart  # 10.00 + 2 x 5.50

    cart = text(post(client, "/cart/items/1/update", {"quantity": "3"}, follow_redirects=True))
    assert "Cart (5)" in cart and "$41.00" in cart  # 3 x 10.00 + 2 x 5.50

    cart = text(post(client, "/cart/items/2/remove", follow_redirects=True))
    assert "Cart (3)" in cart and "$30.00" in cart and "Blue Mug" not in cart

    cart = text(post(client, "/cart/items/1/remove", follow_redirects=True))
    assert "Your cart is empty." in cart


def test_workflow_guest_cart_login_checkout_and_order_history(
    client, other_client, database_factory
):
    """WF-04 and WF-05: guest cart transfer, checkout, order creation,
    then order history and order details."""
    register(client)

    # Shop as a guest first.
    add_to_cart(client, 1, quantity=2)
    add_to_cart(client, 3)
    assert "Cart (3)" in text(client.get("/cart"))

    # Logging in keeps the guest cart (FR-CART-07).
    login(client, EMAIL, PASSWORD)
    assert "Cart (3)" in text(client.get("/cart"))

    # A failed checkout keeps the cart (FR-ORD-03).
    failed = place_order(client, card_number="1234")
    assert failed.status_code == 422 and "Cart (3)" in text(failed)

    # A successful checkout creates the order and empties the cart.
    checkout = text(client.get("/checkout"))
    assert "Jordan Workflow" in checkout and "$27.25" in checkout
    confirmation = text(place_order(client, name="Jordan Workflow", email=EMAIL))
    assert "Order received" in confirmation and "$27.25" in confirmation
    assert "Your cart is empty." in text(client.get("/cart"))

    with database_factory() as database:
        customer = database.scalar(select(Customer).where(Customer.email == EMAIL))
        order = database.scalar(select(Order))
        assert order.customer_id == customer.id
        assert sorted((item.product_name, item.quantity) for item in order.items) == [
            ("Test Product", 2),
            ("Zebra Notebook", 1),
        ]

    # The order appears in the customer's history with its details.
    history = text(client.get("/account/orders"))
    assert f"#{order.id}" in history and "$27.25" in history and "Placed" in history
    details = text(client.get(f"/account/orders/{order.id}"))
    assert "Test Product" in details and "Zebra Notebook" in details and "$20.00" in details

    # The order is still there after logging out and in again on another device.
    logout(client)
    login(other_client, EMAIL, PASSWORD)
    assert f"#{order.id}" in text(other_client.get("/account/orders"))


def test_workflow_wishlist_from_catalog_to_cart(client):
    """WF-06: product catalog to wishlist to cart."""
    # A guest is asked to log in and comes back to the product.
    response = post(client, "/wishlist/items/2")
    assert response.headers["location"] == "/login?next=/products/2"
    response = post(
        client,
        "/login",
        {"email": "pat@example.com", "password": "pat-password-1", "next": "/products/2"},
    )
    assert response.headers["location"] == "/products/2"

    saved = text(post(client, "/wishlist/items/2", follow_redirects=True))
    assert "Saved Blue Mug to your wishlist." in saved
    assert "Saved" in text(client.get("/"))

    wishlist = text(client.get("/wishlist"))
    assert "Blue Mug" in wishlist and "$5.50" in wishlist

    add_to_cart(client, 2)
    assert "Cart (1)" in text(client.get("/cart"))

    emptied = text(post(client, "/wishlist/items/2/remove", follow_redirects=True))
    assert "Product removed from your wishlist." in emptied
    assert "Your wishlist is empty." in text(client.get("/wishlist"))


def test_workflow_admin_manages_orders_and_customers(client, other_client):
    """WF-07: administrator order management and customer management."""
    login(other_client)  # Pat places an order
    add_to_cart(other_client, 1)
    place_order(other_client, name="Pat Customer", email="pat@example.com")

    assert client.get("/admin").status_code == 303
    admin_login(client)

    orders = text(client.get("/admin/orders"))
    assert "#1" in orders and "Pat Customer" in orders
    details = text(client.get("/admin/orders/1"))
    assert "Test Product" in details and "Placed" in details

    post(client, "/admin/orders/1/status", {"status": "Shipped"})
    assert "Shipped" in text(other_client.get("/account/orders/1"))
    post(client, "/admin/orders/1/status", {"status": "Completed"})
    assert "Completed" in text(other_client.get("/account/orders"))

    customers = text(client.get("/admin/customers"))
    assert "Pat Customer" in customers and "Sam Shopper" in customers

    post(client, "/admin/customers/1/status", {"action": "disable"})
    assert other_client.get("/account/orders").status_code == 303  # logged out
    assert login(other_client).status_code == 403

    post(client, "/admin/customers/1/status", {"action": "enable"})
    assert login(other_client).status_code == 303
    assert "Completed" in text(other_client.get("/account/orders"))  # history kept
