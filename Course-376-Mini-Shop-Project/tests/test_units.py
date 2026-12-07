"""Unit-level tests: validation logic, quantity rules, status transitions
and small data-processing functions, tested without the web pages."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import mini_shop.main as main_module
from mini_shop.models import (
    Cart,
    CartItem,
    Customer,
    Order,
    OrderItem,
    Product,
    Wishlist,
)
from mini_shop.schemas import (
    AdminCustomerForm,
    CartQuantityForm,
    CategoryForm,
    CheckoutForm,
    PasswordResetForm,
    ProductForm,
    SignupForm,
    _passes_luhn,
    form_errors,
)
from mini_shop.services import (
    MOCK_CARD_APPROVED,
    MOCK_CARD_DECLINED,
    MockPaymentGateway,
    make_reset_token,
    read_reset_token,
)


def checkout_form(**changes):
    values = {
        "name": "Student Tester",
        "email": "student@example.edu",
        "address": "100 College Avenue",
        "card_number": "4242 4242 4242 4242",
        "card_expiry": "12/99",
        "card_cvv": "123",
    }
    values.update(changes)
    return CheckoutForm(**values)


def errors_for(form_class, **values):
    with pytest.raises(ValidationError) as caught:
        form_class(**values)
    return form_errors(caught.value)


# --- Validation logic ------------------------------------------------------


def test_luhn_check():
    assert _passes_luhn("4242424242424242")
    assert not _passes_luhn("4242424242424241")


def test_checkout_form_cleans_card_number_and_text():
    form = checkout_form(card_number="4242-4242 4242 4242", name="  Student Tester  ")
    assert form.card_number == "4242424242424242"
    assert form.name == "Student Tester"


def test_checkout_form_expiry_rules():
    today = date.today()
    this_month = f"{today.month:02d}/{today.year % 100:02d}"
    assert checkout_form(card_expiry=this_month).card_expiry == this_month

    last_year = f"{today.month:02d}/{(today.year - 1) % 100:02d}"
    with pytest.raises(ValidationError):
        checkout_form(card_expiry=last_year)
    for bad_value in ("13/30", "00/30", "1/30", "12-30", ""):
        with pytest.raises(ValidationError):
            checkout_form(card_expiry=bad_value)


def test_form_errors_gives_one_message_per_field():
    errors = errors_for(
        SignupForm, full_name="", email="nope", shipping_address="x", password="short"
    )
    assert errors == {
        "full_name": "Full name is required.",
        "email": "Enter a valid email address, like name@example.com.",
        "shipping_address": "Shipping address must be at least 10 characters.",
        "password": "Password must be at least 8 characters.",
    }


def test_product_form_rules():
    form = ProductForm(name=" Lamp ", price="12.50", category_id="3", image_url="")
    assert form.name == "Lamp" and form.price == Decimal("12.50") and form.category_id == 3

    errors = errors_for(ProductForm, name="Lamp", price="-0.01", category_id="3")
    assert "price" in errors
    errors = errors_for(ProductForm, name="Lamp", price="1.999", category_id="3")
    assert "price" in errors
    errors = errors_for(
        ProductForm, name="Lamp", price="1", category_id="3", image_url="ftp://x/y.png"
    )
    assert errors == {
        "image_url": "Enter a web address that starts with http:// or https://."
    }


def test_category_form_trims_and_requires_a_name():
    assert CategoryForm(name="  Garden ").name == "Garden"
    assert errors_for(CategoryForm, name="   ") == {"name": "Name is required."}


def test_password_reset_form_requires_matching_passwords():
    errors = errors_for(
        PasswordResetForm, password="long-enough-1", confirm_password="different-1"
    )
    assert errors == {"confirm_password": "The two passwords do not match."}


def test_admin_customer_form_password_rules():
    base = {
        "full_name": "Casey Created",
        "email": "casey@example.com",
        "shipping_address": "77 Admin Lane, Dearborn",
    }
    assert errors_for(AdminCustomerForm, **base, password="", password_required=True) == {
        "password": "Enter a password for the new account."
    }
    # Updating an account: a blank password is allowed, a short one is not.
    assert AdminCustomerForm(**base, password="", password_required=False).password == ""
    assert "password" in errors_for(
        AdminCustomerForm, **base, password="short", password_required=False
    )


# --- Quantity rules --------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "50", "99"])
def test_cart_quantity_accepts_one_to_ninety_nine(value):
    assert CartQuantityForm(quantity=value).quantity == int(value)


@pytest.mark.parametrize("value", ["0", "-1", "100", "abc", "1.5", ""])
def test_cart_quantity_rejects_other_values(value):
    with pytest.raises(ValidationError):
        CartQuantityForm(quantity=value)


def test_cart_item_quantity_is_limited():
    item = CartItem(product_id=1, quantity=1)
    item.change_quantity(500)
    assert item.quantity == 99
    item.change_quantity(0)
    assert item.quantity == 1


def test_cart_add_product_increases_an_existing_line():
    cart = Cart()
    cart.add_product(7, 2)
    cart.add_product(7, 3)
    cart.add_product(8)
    assert {item.product_id: item.quantity for item in cart.items} == {7: 5, 8: 1}


def test_cart_merge_combines_guest_and_saved_quantities():
    cart = Cart()
    cart.add_product(1, 1)
    cart.merge_guest_items({1: 2, 2: 4, 3: 0})
    assert {item.product_id: item.quantity for item in cart.items} == {1: 3, 2: 4}


def test_guest_cart_ignores_bad_session_values(app):
    with app.test_request_context("/"):
        main_module.session["cart"] = {"1": 2, "abc": 5, "3": 0, "4": 500}
        assert main_module.guest_cart() == {1: 2, 4: 99}


# --- Status-transition logic -----------------------------------------------


def test_order_total_and_status_rules():
    order = Order(customer_name="A", email="a@example.com", address="Somewhere 123")
    order.items.append(
        OrderItem(
            product_id=1,
            product_name="One",
            quantity=2,
            price_at_purchase=Decimal("3.50"),
        )
    )
    order.items.append(
        OrderItem(
            product_id=2,
            product_name="Two",
            quantity=1,
            price_at_purchase=Decimal("1.25"),
        )
    )
    order.confirm()
    assert order.total == Decimal("8.25") and order.status == "Placed"

    assert order.next_status == "Shipped"
    assert not order.change_status("Completed")  # cannot skip a step
    assert order.change_status("Shipped")
    assert not order.change_status("Placed")  # cannot go back
    assert order.change_status("Completed")
    assert order.next_status is None
    assert not order.change_status("Shipped")


def test_only_active_customers_can_sign_in():
    customer = Customer(full_name="Pat", email="pat@example.com", status="active")
    assert customer.can_sign_in()
    for status in ("disabled", "deleted"):
        customer.status = status
        assert not customer.can_sign_in()


def test_only_active_products_are_available():
    assert Product(name="Shown", price=1, is_active=True).is_available()
    assert not Product(name="Hidden", price=1, is_active=False).is_available()


# --- Data-processing functions ---------------------------------------------


def test_password_is_hashed_and_verified():
    customer = Customer(full_name="Pat", email="pat@example.com")
    customer.set_password("correct horse battery")
    assert customer.password_hash.startswith("$argon2")
    assert customer.check_password("correct horse battery")
    assert not customer.check_password("wrong password")


def test_wishlist_does_not_store_duplicates():
    wishlist = Wishlist()
    assert wishlist.add_product(5) is True
    assert wishlist.add_product(5) is False
    assert len(wishlist.items) == 1
    assert wishlist.remove(5) is True
    assert wishlist.remove(5) is False


def test_search_pattern_escapes_wildcards():
    assert main_module.like_pattern("Mug") == "%mug%"
    assert main_module.like_pattern("50%_off") == "%50/%/_off%"


def test_safe_local_url_only_accepts_paths_on_this_site(app):
    with app.test_request_context("/", base_url="http://localhost"):
        assert main_module.safe_local_url("/account/orders") == "/account/orders"
        assert main_module.safe_local_url("http://localhost/cart?x=1") == "/cart?x=1"
        for unsafe in ("https://evil.example/", "//evil.example", "/\\evil", "cart", ""):
            assert main_module.safe_local_url(unsafe) is None


def test_money_filter():
    assert main_module.money(Decimal("1234.5")) == "$1,234.50"
    assert main_module.money(0) == "$0.00"


def test_mock_payment_gateway():
    gateway = MockPaymentGateway()
    assert gateway.process_payment(Decimal("10.00"), MOCK_CARD_APPROVED).approved
    declined = gateway.process_payment(Decimal("10.00"), MOCK_CARD_DECLINED)
    assert not declined.approved and "declined" in declined.message
    refused = gateway.process_payment(Decimal("10.00"), "4111111111111111")
    assert not refused.approved and "real cards are not accepted" in refused.message


def test_password_reset_token_round_trip():
    customer = SimpleNamespace(id=7, password_hash="$argon2id$" + "a" * 40)
    token = make_reset_token("secret", customer)
    assert read_reset_token("secret", token) == {"id": 7, "sig": "a" * 16}
    assert read_reset_token("another-secret", token) is None
    assert read_reset_token("secret", token + "x") is None
    assert read_reset_token("secret", "not-a-token") is None
