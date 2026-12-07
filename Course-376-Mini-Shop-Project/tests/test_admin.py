"""Administrator features: FR-ADM-01 .. FR-ADM-06 and FR-ADM-08 .. FR-ADM-13."""

import pytest
from sqlalchemy import func, select

from mini_shop.models import CartItem, Category, Customer, Order, Product, WishlistItem

from helpers import (
    CUSTOMER_EMAIL,
    CUSTOMER_PASSWORD,
    add_to_cart,
    admin_login,
    login,
    place_order,
    post,
    text,
)

ADMIN_PAGES = (
    "/admin",
    "/admin/products/new",
    "/admin/products/1/edit",
    "/admin/products/1/delete",
    "/admin/categories",
    "/admin/categories/3/delete",
    "/admin/customers",
    "/admin/customers/new",
    "/admin/customers/1/edit",
    "/admin/customers/1/delete",
    "/admin/orders",
)

PRODUCT = {
    "name": "Green Kettle",
    "description": "Boils water quickly.",
    "price": "24.99",
    "image_url": "",
    "category_id": "2",
    "is_active": "on",
}

NEW_CUSTOMER = {
    "full_name": "Casey Created",
    "email": "casey@example.com",
    "shipping_address": "77 Admin Lane, Dearborn, MI",
    "password": "casey-password-1",
}


@pytest.fixture()
def admin(client):
    admin_login(client)
    return client


# --- FR-ADM-01: authentication --------------------------------------------


@pytest.mark.parametrize("page", ADMIN_PAGES)
def test_admin_pages_send_guests_to_admin_login(client, page):
    response = client.get(page)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


@pytest.mark.parametrize("page", ADMIN_PAGES)
def test_admin_pages_deny_customers(client, page):
    login(client)
    response = client.get(page)
    assert response.status_code == 403
    assert "Access denied" in text(response)


def test_admin_actions_are_blocked_without_login(client, database_factory):
    assert post(client, "/admin/products/1/toggle").status_code == 303
    assert post(client, "/admin/products/1/delete", {"confirm": "yes"}).status_code == 303
    with database_factory() as database:
        product = database.get(Product, 1)
        assert product is not None and product.is_active


def test_admin_login_with_wrong_password(client):
    response = admin_login(client, password="wrong")
    assert response.status_code == 303
    assert "Invalid username or password." in text(client.get("/admin/login"))
    assert client.get("/admin").status_code == 303


def test_admin_logout(admin):
    post(admin, "/admin/logout")
    assert admin.get("/admin").status_code == 303


# --- FR-ADM-02 .. FR-ADM-05: products -------------------------------------


def test_create_product(admin, database_factory):
    response = post(admin, "/admin/products/new", PRODUCT, follow_redirects=True)
    assert "Product created." in text(response)
    with database_factory() as database:
        product = database.scalar(select(Product).where(Product.name == "Green Kettle"))
        assert str(product.price) == "24.99" and product.category_id == 2
    assert "Green Kettle" in text(admin.get("/"))


def test_create_product_validation(admin, database_factory):
    response = post(
        admin,
        "/admin/products/new",
        dict(PRODUCT, name="", price="-1", category_id="999", image_url="javascript:alert(1)"),
    )
    html = text(response)
    assert response.status_code == 422
    assert "Name is required." in html
    assert "Enter a price of 0.00 or more with at most two decimal places." in html
    assert "Choose an existing category." in html
    assert "Enter a web address that starts with http:// or https://." in html
    with database_factory() as database:
        assert database.scalar(select(func.count(Product.id))) == 4


def test_update_product(admin, database_factory):
    response = post(
        admin,
        "/admin/products/1/edit",
        dict(PRODUCT, name="Edited Product", price="11.25"),
        follow_redirects=True,
    )
    assert "Product updated." in text(response)
    with database_factory() as database:
        product = database.get(Product, 1)
        assert product.name == "Edited Product" and str(product.price) == "11.25"


def test_edit_form_shows_current_values(admin):
    html = text(admin.get("/admin/products/2/edit"))
    assert 'value="Blue Mug"' in html
    assert "Ceramic cup for coffee" in html


def test_toggle_hides_and_shows_product(admin, database_factory):
    response = post(admin, "/admin/products/1/toggle", follow_redirects=True)
    assert "Test Product is now hidden from the catalog." in text(response)
    assert "Test Product" not in text(admin.get("/?q=Test"))

    post(admin, "/admin/products/1/toggle")
    with database_factory() as database:
        assert database.get(Product, 1).is_active


def test_delete_asks_are_you_sure_first(admin, database_factory):
    page = admin.get("/admin/products/1/delete")
    assert page.status_code == 200
    assert "Are you sure?" in text(page) and "Test Product" in text(page)

    # Without the confirmation nothing is deleted.
    response = post(admin, "/admin/products/1/delete")
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/products/1/delete"
    with database_factory() as database:
        assert database.get(Product, 1) is not None


def test_confirmed_delete_removes_product_but_keeps_order_history(
    admin, other_client, database_factory
):
    login(other_client)
    add_to_cart(other_client, 1)
    place_order(other_client)
    add_to_cart(other_client, 1)
    post(other_client, "/wishlist/items/1")

    response = post(
        admin, "/admin/products/1/delete", {"confirm": "yes"}, follow_redirects=True
    )
    assert "Product deleted." in text(response)
    with database_factory() as database:
        assert database.get(Product, 1) is None
        assert database.scalar(select(func.count(CartItem.id))) == 0
        assert database.scalar(select(func.count(WishlistItem.id))) == 0
        assert database.scalar(select(Order)).items[0].product_name == "Test Product"
    assert "Test Product" in text(other_client.get("/account/orders/1"))


# --- FR-ADM-06: categories ------------------------------------------------


def test_create_category(admin, database_factory):
    response = post(admin, "/admin/categories", {"name": "  Garden  "}, follow_redirects=True)
    assert "Category created." in text(response)
    with database_factory() as database:
        assert database.scalar(select(Category).where(Category.name == "Garden"))


def test_category_name_must_be_unique_and_not_empty(admin, database_factory):
    assert "That category already exists." in text(
        post(admin, "/admin/categories", {"name": "Kitchen"}, follow_redirects=True)
    )
    assert "Name is required." in text(
        post(admin, "/admin/categories", {"name": "   "}, follow_redirects=True)
    )
    with database_factory() as database:
        assert database.scalar(select(func.count(Category.id))) == 3


def test_rename_category(admin, database_factory):
    response = post(
        admin, "/admin/categories/2/rename", {"name": "Kitchenware"}, follow_redirects=True
    )
    assert "Category renamed." in text(response)
    assert "Kitchenware" in text(admin.get("/"))

    response = post(
        admin, "/admin/categories/2/rename", {"name": "Test"}, follow_redirects=True
    )
    assert "Enter a unique category name." in text(response)
    with database_factory() as database:
        assert database.get(Category, 2).name == "Kitchenware"


def test_category_with_products_cannot_be_deleted(admin, database_factory):
    assert "cannot be deleted yet" in text(admin.get("/admin/categories/2/delete"))
    response = post(
        admin, "/admin/categories/2/delete", {"confirm": "yes"}, follow_redirects=True
    )
    assert "Move or delete this category&#39;s products first." in text(response)
    with database_factory() as database:
        assert database.get(Category, 2) is not None


def test_empty_category_is_deleted_after_confirmation(admin, database_factory):
    assert "Are you sure?" in text(admin.get("/admin/categories/3/delete"))
    assert post(admin, "/admin/categories/3/delete").headers["location"] == (
        "/admin/categories/3/delete"
    )
    response = post(
        admin, "/admin/categories/3/delete", {"confirm": "yes"}, follow_redirects=True
    )
    assert "Category deleted." in text(response)
    with database_factory() as database:
        assert database.get(Category, 3) is None


# --- FR-ADM-08 .. FR-ADM-10: customer accounts ----------------------------


def test_customer_list(admin):
    html = text(admin.get("/admin/customers"))
    assert "Pat Customer" in html and "sam@example.com" in html
    assert "Active" in html


def test_admin_creates_customer(admin, other_client, database_factory):
    response = post(admin, "/admin/customers/new", NEW_CUSTOMER, follow_redirects=True)
    assert "Customer account created." in text(response)
    with database_factory() as database:
        customer = database.scalar(
            select(Customer).where(Customer.email == "casey@example.com")
        )
        assert customer.password_hash.startswith("$argon2")
    assert login(other_client, "casey@example.com", "casey-password-1").status_code == 303


def test_admin_create_customer_validation(admin, database_factory):
    response = post(
        admin,
        "/admin/customers/new",
        dict(NEW_CUSTOMER, email=CUSTOMER_EMAIL, password=""),
    )
    html = text(response)
    assert response.status_code == 422
    assert "An account with this email already exists." in html
    assert "Enter a password for the new account." in html
    with database_factory() as database:
        assert database.scalar(select(func.count(Customer.id))) == 2


def test_admin_updates_customer(admin, other_client, database_factory):
    response = post(
        admin,
        "/admin/customers/1/edit",
        {
            "full_name": "Pat Updated",
            "email": "pat.updated@example.com",
            "shipping_address": "9 Changed Road, Dearborn, MI",
            "password": "",
        },
        follow_redirects=True,
    )
    assert "Customer account updated." in text(response)
    with database_factory() as database:
        customer = database.get(Customer, 1)
        assert customer.full_name == "Pat Updated"
    # A blank password keeps the current one.
    assert (
        login(other_client, "pat.updated@example.com", CUSTOMER_PASSWORD).status_code
        == 303
    )


def test_admin_can_set_a_new_password_for_a_customer(admin, other_client):
    post(
        admin,
        "/admin/customers/1/edit",
        {
            "full_name": "Pat Customer",
            "email": CUSTOMER_EMAIL,
            "shipping_address": "1 Main Street, Dearborn, MI",
            "password": "admin-set-password",
        },
    )
    assert login(other_client, password=CUSTOMER_PASSWORD).status_code == 401
    assert login(other_client, password="admin-set-password").status_code == 303


def test_disable_and_enable_customer(admin, other_client, database_factory):
    response = post(
        admin, "/admin/customers/1/status", {"action": "disable"}, follow_redirects=True
    )
    assert "account was disabled" in text(response)
    blocked = login(other_client)
    assert blocked.status_code == 403
    assert "This account has been disabled." in text(blocked)

    post(admin, "/admin/customers/1/status", {"action": "enable"})
    with database_factory() as database:
        assert database.get(Customer, 1).status == "active"
    assert login(other_client).status_code == 303


def test_disabling_logs_out_a_customer_who_is_signed_in(admin, other_client):
    login(other_client)
    assert other_client.get("/account").status_code == 200
    post(admin, "/admin/customers/1/status", {"action": "disable"})
    assert other_client.get("/account").status_code == 303


def test_customer_delete_is_a_soft_delete_that_keeps_orders(
    admin, other_client, database_factory
):
    login(other_client)
    add_to_cart(other_client, 1)
    place_order(other_client)

    page = text(admin.get("/admin/customers/1/delete"))
    assert "Are you sure?" in page and "1 past order" in page
    assert post(admin, "/admin/customers/1/delete").headers["location"] == (
        "/admin/customers/1/delete"
    )

    response = post(
        admin, "/admin/customers/1/delete", {"confirm": "yes"}, follow_redirects=True
    )
    assert "account was deactivated" in text(response)
    with database_factory() as database:
        customer = database.get(Customer, 1)
        assert customer is not None and customer.status == "deleted"
        order = database.scalar(select(Order))
        assert order.customer_id == 1 and order.items[0].product_name == "Test Product"
    assert login(other_client).status_code == 403
    assert "Deactivated" in text(admin.get("/admin/customers"))
    assert "#1" in text(admin.get("/admin/orders"))


def test_unknown_status_action_is_rejected(admin, database_factory):
    response = post(
        admin, "/admin/customers/1/status", {"action": "explode"}, follow_redirects=True
    )
    assert "That change is not available for this account." in text(response)
    with database_factory() as database:
        assert database.get(Customer, 1).status == "active"


# --- FR-ADM-11 .. FR-ADM-13: orders ---------------------------------------


@pytest.fixture()
def order(other_client):
    """Order #1, placed by Pat."""
    login(other_client)
    add_to_cart(other_client, 2, quantity=2)
    place_order(other_client, name="Pat Customer", email=CUSTOMER_EMAIL)
    return 1


def test_admin_sees_all_orders(admin, order, client, database_factory):
    html = text(admin.get("/admin/orders"))
    assert "#1" in html and "Pat Customer" in html and "$11.00" in html
    assert "Placed" in html


def test_admin_order_list_can_be_filtered_by_status(admin, order):
    assert "#1" in text(admin.get("/admin/orders?status=Placed"))
    assert "No orders match this view." in text(admin.get("/admin/orders?status=Shipped"))


def test_admin_order_details(admin, order):
    html = text(admin.get("/admin/orders/1"))
    assert "Order #1" in html
    assert "Blue Mug" in html and "$5.50" in html and "$11.00" in html
    assert CUSTOMER_EMAIL in html
    assert "100 College Avenue, Dearborn" in html


def test_order_status_moves_forward(admin, order, other_client, database_factory):
    response = post(
        admin, "/admin/orders/1/status", {"status": "Shipped"}, follow_redirects=True
    )
    assert "Order #1 is now Shipped." in text(response)
    assert "Shipped" in text(other_client.get("/account/orders"))

    post(admin, "/admin/orders/1/status", {"status": "Completed"})
    with database_factory() as database:
        assert database.get(Order, 1).status == "Completed"
    assert "No further status changes are available." in text(admin.get("/admin/orders/1"))


@pytest.mark.parametrize("bad_status", ["Completed", "Placed", "Cancelled", ""])
def test_order_status_cannot_skip_or_go_back(admin, order, database_factory, bad_status):
    response = post(
        admin, "/admin/orders/1/status", {"status": bad_status}, follow_redirects=True
    )
    assert "That status change is not allowed for this order." in text(response)
    with database_factory() as database:
        assert database.get(Order, 1).status == "Placed"


def test_customers_cannot_change_order_status(order, other_client, database_factory):
    response = post(other_client, "/admin/orders/1/status", {"status": "Shipped"})
    assert response.status_code == 403
    with database_factory() as database:
        assert database.get(Order, 1).status == "Placed"
