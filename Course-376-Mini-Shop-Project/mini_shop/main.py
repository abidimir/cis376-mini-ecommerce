"""Flask routes for the server-rendered customer and admin pages.

Route responsibilities (component diagram CMP-01):
Catalog, Accounts, Cart, Checkout, Wishlist and Admin.
"""

import os
import secrets
import time
from datetime import timedelta
from decimal import Decimal
from functools import wraps
from urllib.parse import urlsplit

from flask import (
    Flask,
    abort,
    flash,
    g,
    get_flashed_messages,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from pydantic import ValidationError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .database import SessionLocal
from .models import (
    CUSTOMER_ACTIVE,
    CUSTOMER_DELETED,
    CUSTOMER_DISABLED,
    MAX_ITEM_QUANTITY,
    ORDER_STATUSES,
    Admin,
    Cart,
    CartItem,
    Category,
    Customer,
    Order,
    OrderItem,
    Product,
    Wishlist,
    WishlistItem,
)
from .schemas import (
    AdminCustomerForm,
    CartQuantityForm,
    CategoryForm,
    CheckoutForm,
    PasswordResetForm,
    ProductForm,
    ProfileForm,
    SignupForm,
    form_errors,
)
from .services import (
    MockPaymentGateway,
    make_reset_token,
    read_reset_token,
    send_password_reset_email,
)


SESSION_TIMEOUT_MINUTES = 30

app = Flask(
    __name__,
    template_folder="../templates",
    static_folder="../static",
)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY", "dev-only-change-me"),
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=SESSION_TIMEOUT_MINUTES),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_HTTPONLY=True,
    # Set SESSION_COOKIE_SECURE=1 when the site is served over HTTPS.
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "0") == "1",
    # Show the password-reset link on screen when no mail server is set up.
    # Only for local development and course demonstrations.
    SHOW_RESET_LINKS=os.getenv("SHOW_RESET_LINKS", "0") == "1",
)

payment_gateway = MockPaymentGateway()


# ---------------------------------------------------------------------------
# Database session, security and shared page values
# ---------------------------------------------------------------------------


def get_db():
    """Open one database session for the current web request."""
    if "database" not in g:
        g.database = SessionLocal()
    return g.database


@app.teardown_appcontext
def close_db(error=None):
    database = g.pop("database", None)
    if database is not None:
        database.close()


def new_csrf_token():
    session["csrf_token"] = secrets.token_urlsafe(32)


def check_csrf():
    saved_token = session.get("csrf_token", "")
    submitted_token = request.form.get("csrf_token", "")
    if not saved_token or not secrets.compare_digest(saved_token, submitted_token):
        abort(400, description="Invalid form security token")


@app.before_request
def prepare_session():
    if request.endpoint == "static":
        return None
    session.permanent = True
    if "csrf_token" not in session:
        new_csrf_token()

    # FR-SEC-03 / NFR-SEC-02: log the user out after 30 minutes of inactivity.
    if "customer_id" in session or "admin_id" in session:
        now = int(time.time())
        last_activity = session.get("last_activity", now)
        if now - last_activity > SESSION_TIMEOUT_MINUTES * 60:
            was_admin = "admin_id" in session
            session.clear()
            new_csrf_token()
            flash(
                "You were logged out after 30 minutes of inactivity. "
                "Please log in again.",
                "warning",
            )
            target = "admin_login_page" if was_admin else "login"
            return redirect(url_for(target), code=303)
        session["last_activity"] = now

    # FR-SEC-01 / NFR-SEC-03: every state-changing form needs a valid token.
    if request.method == "POST":
        check_csrf()
    return None


def current_customer():
    """Return the logged-in customer, or None for guests and admins."""
    if "customer" not in g:
        customer = None
        customer_id = session.get("customer_id")
        if customer_id is not None:
            customer = get_db().get(Customer, customer_id)
            if customer is None or not customer.can_sign_in():
                # The account was disabled or deactivated after login.
                session.pop("customer_id", None)
                session.pop("customer_name", None)
                customer = None
        g.customer = customer
    return g.customer


def cart_item_count():
    customer = current_customer()
    if customer is None:
        return sum(int(quantity) for quantity in session.get("cart", {}).values())
    return get_db().scalar(
        select(func.coalesce(func.sum(CartItem.quantity), 0))
        .join(Cart)
        .where(Cart.customer_id == customer.id)
    )


@app.context_processor
def shared_page_values():
    messages = [
        {"category": category, "text": text}
        for category, text in get_flashed_messages(with_categories=True)
    ]
    customer = current_customer()
    return {
        "csrf_token": session.get("csrf_token", ""),
        "messages": messages,
        "cart_count": cart_item_count(),
        "current_admin": session.get("admin_username"),
        "current_customer": customer.full_name if customer else None,
    }


@app.template_filter("money")
def money(value):
    return f"${Decimal(value):,.2f}"


@app.template_filter("datetime")
def format_datetime(value):
    return value.strftime("%b %d, %Y at %I:%M %p UTC") if value else ""


def admin_required(view):
    """FR-ADM-01: only an authenticated administrator may use admin pages."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if "admin_id" not in session:
            if current_customer() is not None:
                abort(403)
            flash("Please log in as an administrator.", "danger")
            return redirect(url_for("admin_login_page"), code=303)
        return view(*args, **kwargs)

    return wrapped


def customer_required(view):
    """Send guests to the login page before a customer-only page."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_customer() is None:
            flash("Please log in to continue.", "warning")
            next_url = request.full_path.rstrip("?") if request.method == "GET" else ""
            return redirect(url_for("login", next=next_url or None), code=303)
        return view(*args, **kwargs)

    return wrapped


def find_or_404(model, item_id):
    item = get_db().get(model, item_id)
    if item is None:
        abort(404)
    return item


def safe_local_url(target):
    """Accept only paths on this site so redirects cannot leave it."""
    if not target:
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        if parts.netloc != request.host:
            return None
        target = parts.path + (f"?{parts.query}" if parts.query else "")
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    return target


def redirect_back(default_endpoint, **values):
    target = safe_local_url(request.referrer) or url_for(default_endpoint, **values)
    return redirect(target, code=303)


@app.route("/api/health")
def health_check():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Catalog (FR-CAT-01 .. FR-CAT-06)
# ---------------------------------------------------------------------------

SORT_OPTIONS = {
    "name_asc": ("Name: A to Z", Product.name.asc()),
    "name_desc": ("Name: Z to A", Product.name.desc()),
    "price_asc": ("Price: low to high", Product.price.asc()),
    "price_desc": ("Price: high to low", Product.price.desc()),
}
DEFAULT_SORT = "name_asc"


def like_pattern(term):
    escaped = term.replace("/", "//").replace("%", "/%").replace("_", "/_")
    return f"%{escaped.lower()}%"


def wishlist_product_ids():
    customer = current_customer()
    if customer is None or customer.wishlist is None:
        return set()
    return {item.product_id for item in customer.wishlist.items}


@app.route("/")
def catalog():
    keyword = " ".join(request.args.get("q", "").split())[:100]
    category_id = request.args.get("category", type=int)
    sort = request.args.get("sort", DEFAULT_SORT)
    if sort not in SORT_OPTIONS:
        sort = DEFAULT_SORT

    # One query so search, category filter and sort work together (FR-CAT-06).
    query = select(Product).where(Product.is_active.is_(True))
    for term in keyword.split():
        pattern = like_pattern(term)
        query = query.where(
            or_(
                func.lower(Product.name).like(pattern, escape="/"),
                func.lower(Product.description).like(pattern, escape="/"),
            )
        )
    if category_id:
        query = query.where(Product.category_id == category_id)
    query = query.order_by(SORT_OPTIONS[sort][1], Product.id)

    database = get_db()
    products = database.scalars(query).all()
    categories = database.scalars(select(Category).order_by(Category.name)).all()
    return render_template(
        "catalog.html",
        products=products,
        categories=categories,
        keyword=keyword,
        selected_category=category_id,
        sort=sort,
        sort_options={key: label for key, (label, _) in SORT_OPTIONS.items()},
        is_filtered=bool(keyword or category_id),
        wishlist_ids=wishlist_product_ids(),
    )


@app.route("/products/<int:product_id>")
def product_detail(product_id):
    product = find_or_404(Product, product_id)
    if not product.is_available():
        # UC-5 2a: tell the shopper the product is no longer available.
        return render_template("product_unavailable.html"), 404
    return render_template(
        "product_detail.html",
        product=product,
        in_wishlist=product.id in wishlist_product_ids(),
    )


# ---------------------------------------------------------------------------
# Shopping cart (FR-CART-01 .. FR-CART-08)
# ---------------------------------------------------------------------------


def customer_cart(customer, create=False):
    cart = customer.cart
    if cart is None and create:
        cart = Cart(customer=customer)
        get_db().add(cart)
    return cart


def guest_cart():
    """The guest cart as {product_id: quantity} with clean integer values."""
    items = {}
    for key, quantity in session.get("cart", {}).items():
        if str(key).isdigit() and int(quantity) > 0:
            items[int(key)] = min(int(quantity), MAX_ITEM_QUANTITY)
    return items


def save_guest_cart(items):
    session["cart"] = {str(product_id): quantity for product_id, quantity in items.items()}


def cart_rows():
    """Cart lines for the current shopper: guest (session) or customer (database)."""
    customer = current_customer()
    if customer is not None:
        cart = customer.cart
        pairs = [(item.product, item.quantity) for item in cart.items] if cart else []
    else:
        items = guest_cart()
        products = (
            get_db().scalars(select(Product).where(Product.id.in_(list(items)))).all()
            if items
            else []
        )
        pairs = [(product, items[product.id]) for product in products]
    rows = [
        {
            "product": product,
            "quantity": quantity,
            "line_total": product.price * quantity,
        }
        for product, quantity in pairs
        if product is not None and quantity > 0
    ]
    rows.sort(key=lambda row: row["product"].name.lower())
    return rows


def cart_total(rows):
    return sum((row["line_total"] for row in rows), Decimal("0.00"))


def remove_unavailable_cart_items():
    """FR-CART-08: drop products an admin hid or deleted, and tell the shopper."""
    removed = []
    customer = current_customer()
    if customer is not None:
        cart = customer.cart
        for item in list(cart.items) if cart else []:
            if item.product is None or not item.product.is_available():
                removed.append(item.product.name if item.product else "An item")
                cart.items.remove(item)
        if removed:
            get_db().commit()
    else:
        items = guest_cart()
        products = (
            {
                product.id: product
                for product in get_db().scalars(
                    select(Product).where(Product.id.in_(list(items)))
                )
            }
            if items
            else {}
        )
        for product_id in list(items):
            product = products.get(product_id)
            if product is None or not product.is_available():
                removed.append(product.name if product else "An item")
                del items[product_id]
        if removed or len(items) != len(session.get("cart", {})):
            save_guest_cart(items)
    if removed:
        names = ", ".join(removed)
        verb = "is" if len(removed) == 1 else "are"
        flash(
            f"{names} {verb} no longer available and has been removed from your cart.",
            "warning",
        )
    return removed


def submitted_quantity(default=None):
    """Read and validate the quantity field. Returns None when invalid."""
    raw = request.form.get("quantity", "")
    if raw == "" and default is not None:
        return default
    try:
        return CartQuantityForm(quantity=raw).quantity
    except ValidationError:
        return None


@app.route("/cart/items/<int:product_id>", methods=["POST"])
def add_to_cart(product_id):
    product = get_db().get(Product, product_id)
    if product is None or not product.is_available():
        # UC-8 2a: reject the request with a clear message.
        flash("Sorry, that product is no longer available.", "danger")
        return redirect_back("catalog")
    quantity = submitted_quantity(default=1)
    if quantity is None:
        flash("Enter a quantity between 1 and 99.", "danger")
        return redirect_back("product_detail", product_id=product.id)

    customer = current_customer()
    if customer is not None:
        customer_cart(customer, create=True).add_product(product.id, quantity)
        get_db().commit()
    else:
        items = guest_cart()
        items[product.id] = min(items.get(product.id, 0) + quantity, MAX_ITEM_QUANTITY)
        save_guest_cart(items)
    flash(f"Added {product.name} to your cart.", "success")
    return redirect_back("catalog")


@app.route("/cart")
def view_cart():
    remove_unavailable_cart_items()
    rows = cart_rows()
    return render_template("cart.html", rows=rows, total=cart_total(rows))


@app.route("/cart/items/<int:product_id>/update", methods=["POST"])
def update_cart_item(product_id):
    quantity = submitted_quantity()
    if quantity is None:
        flash("Enter a quantity between 1 and 99.", "danger")
        return redirect(url_for("view_cart"), code=303)

    customer = current_customer()
    updated = False
    if customer is not None:
        cart = customer.cart
        item = cart.find_item(product_id) if cart else None
        if item is not None:
            item.change_quantity(quantity)
            get_db().commit()
            updated = True
    else:
        items = guest_cart()
        if product_id in items:
            items[product_id] = quantity
            save_guest_cart(items)
            updated = True
    if updated:
        flash("Cart quantity updated.", "success")
    else:
        flash("That item is not in your cart.", "danger")
    return redirect(url_for("view_cart"), code=303)


@app.route("/cart/items/<int:product_id>/remove", methods=["POST"])
def remove_from_cart(product_id):
    customer = current_customer()
    if customer is not None:
        cart = customer.cart
        item = cart.find_item(product_id) if cart else None
        if item is not None:
            cart.items.remove(item)
            get_db().commit()
    else:
        items = guest_cart()
        items.pop(product_id, None)
        save_guest_cart(items)
    flash("Item removed from the cart.", "success")
    return redirect(url_for("view_cart"), code=303)


# ---------------------------------------------------------------------------
# Checkout and orders (FR-ORD-01 .. FR-ORD-06)
# ---------------------------------------------------------------------------


def can_view_order(order):
    """FR-SEC-04: an order is visible to its owner and to administrators."""
    if "admin_id" in session:
        return True
    customer = current_customer()
    if order.customer_id is not None:
        return customer is not None and customer.id == order.customer_id
    return order.id in session.get("guest_orders", [])


def checkout_form_values():
    return {
        "name": request.form.get("name", ""),
        "email": request.form.get("email", ""),
        "address": request.form.get("address", ""),
        "card_number": request.form.get("card_number", ""),
        "card_expiry": request.form.get("card_expiry", ""),
        "card_cvv": request.form.get("card_cvv", ""),
    }


def checkout_page_response(rows, values, errors=None, status=200):
    # The security code is never sent back to the browser.
    shown = dict(values, card_cvv="")
    return (
        render_template(
            "checkout.html",
            rows=rows,
            total=cart_total(rows),
            form=shown,
            errors=errors or {},
            checkout_token=session.get("checkout_token", ""),
        ),
        status,
    )


@app.route("/checkout")
def checkout_page():
    removed = remove_unavailable_cart_items()
    rows = cart_rows()
    if not rows:
        flash("Your cart is empty.", "danger")
        # UC-11 2a2: back to the store when validation emptied the cart.
        return redirect(url_for("catalog" if removed else "view_cart"), code=303)

    # A fresh token per checkout form stops duplicate orders (FR-ORD-06).
    session["checkout_token"] = secrets.token_urlsafe(24)
    customer = current_customer()
    values = {}
    if customer is not None:
        values = {
            "name": customer.full_name,
            "email": customer.email,
            "address": customer.shipping_address,
        }
    return checkout_page_response(rows, values)


@app.route("/checkout", methods=["POST"])
def submit_checkout():
    database = get_db()
    token = request.form.get("checkout_token", "")

    # FR-ORD-06: a repeated submit (double click, refresh, back button)
    # finds the order that was already created instead of making another.
    if token:
        existing = database.scalar(select(Order).where(Order.checkout_token == token))
        if existing is not None and can_view_order(existing):
            return redirect(
                url_for("order_confirmation", order_id=existing.id), code=303
            )

    removed = remove_unavailable_cart_items()
    rows = cart_rows()
    if not rows:
        flash("Your cart is empty.", "danger")
        return redirect(url_for("catalog" if removed else "view_cart"), code=303)

    if not token or token != session.get("checkout_token"):
        flash(
            "That checkout form was out of date. Please review your order and try again.",
            "warning",
        )
        return redirect(url_for("checkout_page"), code=303)

    values = checkout_form_values()
    if removed:
        # The total changed, so ask the shopper to review before paying.
        return checkout_page_response(rows, values, status=409)

    try:
        form = CheckoutForm(**values)
    except ValidationError as error:
        # FR-ORD-03: the cart and the typed values are kept.
        return checkout_page_response(rows, values, form_errors(error), status=422)

    total = cart_total(rows)
    payment = payment_gateway.process_payment(total, form.card_number)
    if not payment.approved:
        return checkout_page_response(
            rows, values, {"card_number": payment.message}, status=402
        )

    customer = current_customer()
    order = Order(
        customer_id=customer.id if customer else None,
        customer_name=form.name,
        email=str(form.email),
        address=form.address,
        checkout_token=token,
    )
    for row in rows:
        product = row["product"]
        order.items.append(
            OrderItem(
                product_id=product.id,
                product_name=product.name,
                quantity=row["quantity"],
                price_at_purchase=product.price,
            )
        )
    order.confirm()

    # FR-ORD-04 / NFR-DATA-01: the order, its item snapshots and the cart
    # clean-up are saved in one transaction. If anything fails, nothing is saved.
    try:
        database.add(order)
        if customer is not None and customer.cart is not None:
            customer.cart.items.clear()
        database.commit()
    except IntegrityError:
        database.rollback()
        existing = database.scalar(select(Order).where(Order.checkout_token == token))
        if existing is not None and can_view_order(existing):
            return redirect(
                url_for("order_confirmation", order_id=existing.id), code=303
            )
        flash("We could not place your order. Your cart has been kept.", "danger")
        return redirect(url_for("checkout_page"), code=303)
    except SQLAlchemyError:
        database.rollback()
        app.logger.exception("Order could not be saved.")
        return checkout_page_response(
            rows,
            values,
            {"form": "We could not place your order. Your cart has been kept - please try again."},
            status=500,
        )

    if customer is None:
        session["cart"] = {}
        session["guest_orders"] = (session.get("guest_orders", []) + [order.id])[-20:]
    session.pop("checkout_token", None)
    return redirect(url_for("order_confirmation", order_id=order.id), code=303)


@app.route("/orders/<int:order_id>/confirmation")
def order_confirmation(order_id):
    order = find_or_404(Order, order_id)
    if not can_view_order(order):
        abort(403)
    return render_template("confirmation.html", order=order)


# ---------------------------------------------------------------------------
# Customer accounts (FR-ACC-01 .. FR-ACC-09)
# ---------------------------------------------------------------------------


def email_in_use(email, except_customer_id=None):
    query = select(Customer).where(Customer.email == email)
    if except_customer_id is not None:
        query = query.where(Customer.id != except_customer_id)
    return get_db().scalar(query) is not None


def start_customer_session(customer):
    """Log a customer in and move the guest cart into the saved cart.

    FR-CART-07 / UC-10: quantities of matching products are combined, and
    the guest cart is cleared only after the merge has been committed.
    """
    database = get_db()
    guest_items = guest_cart()
    if guest_items:
        existing_ids = set(
            database.scalars(select(Product.id).where(Product.id.in_(list(guest_items))))
        )
        try:
            customer_cart(customer, create=True).merge_guest_items(
                {
                    product_id: quantity
                    for product_id, quantity in guest_items.items()
                    if product_id in existing_ids
                }
            )
            database.commit()
        except SQLAlchemyError:
            database.rollback()
            app.logger.exception("Guest cart could not be merged.")

    session.clear()
    new_csrf_token()
    session["customer_id"] = customer.id
    session["customer_name"] = customer.full_name
    session["last_activity"] = int(time.time())
    g.pop("customer", None)


def start_admin_session(admin):
    session.clear()
    new_csrf_token()
    session["admin_id"] = admin.id
    session["admin_username"] = admin.username
    session["last_activity"] = int(time.time())
    g.pop("customer", None)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return render_template("signup.html", form={}, errors={})

    values = {
        "full_name": request.form.get("full_name", ""),
        "email": request.form.get("email", "").strip().lower(),
        "shipping_address": request.form.get("shipping_address", ""),
        "password": request.form.get("password", ""),
    }
    shown = dict(values, password="")

    try:
        form = SignupForm(**values)
    except ValidationError as error:
        return (
            render_template("signup.html", form=shown, errors=form_errors(error)),
            422,
        )

    email = str(form.email).lower()
    if email_in_use(email):
        # UC-1 6a: never create a duplicate account.
        errors = {"email": "An account with this email already exists."}
        return render_template("signup.html", form=shown, errors=errors), 409

    customer = Customer(
        full_name=form.full_name,
        email=email,
        shipping_address=form.shipping_address,
    )
    customer.set_password(form.password)
    database = get_db()
    database.add(customer)
    try:
        database.commit()
    except IntegrityError:
        database.rollback()
        errors = {"email": "An account with this email already exists."}
        return render_template("signup.html", form=shown, errors=errors), 409

    flash("Your account was created. Please log in.", "success")
    return redirect(url_for("login"), code=303)


@app.route("/login", methods=["GET", "POST"])
def login():
    next_url = safe_local_url(request.values.get("next", ""))
    if request.method == "GET":
        return render_template("login.html", next_url=next_url, email="")

    identifier = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    if not identifier or not password:
        # UC-2 4a: incomplete information.
        flash("Enter your email and password.", "danger")
        return (
            render_template("login.html", next_url=next_url, email=identifier),
            422,
        )

    database = get_db()
    customer = database.scalar(
        select(Customer).where(Customer.email == identifier.lower())
    )
    if customer is not None and customer.check_password(password):
        if not customer.can_sign_in():
            # UC-2 5b: disabled or deactivated accounts cannot log in.
            flash(
                "This account has been disabled. Please contact the store administrator.",
                "danger",
            )
            return (
                render_template("login.html", next_url=next_url, email=identifier),
                403,
            )
        start_customer_session(customer)
        flash(f"Welcome back, {customer.full_name}!", "success")
        return redirect(next_url or url_for("catalog"), code=303)

    # UC-2 step 7: the same login form also recognises an administrator.
    admin = None
    if customer is None:
        admin = database.scalar(select(Admin).where(Admin.username == identifier))
    if admin is not None and admin.check_password(password):
        start_admin_session(admin)
        flash("Welcome to the admin area.", "success")
        return redirect(url_for("admin_dashboard"), code=303)

    flash("Invalid email or password.", "danger")
    return render_template("login.html", next_url=next_url, email=identifier), 401


@app.route("/logout", methods=["POST"])
def logout():
    # FR-ACC-04: the saved cart lives in the database, so ending the
    # session does not remove it.
    session.clear()
    new_csrf_token()
    flash("You have been logged out.", "success")
    return redirect(url_for("catalog"), code=303)


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        return render_template("forgot_password.html", sent=False)

    email = request.form.get("email", "").strip().lower()
    customer = get_db().scalar(select(Customer).where(Customer.email == email))
    demo_link = None
    if customer is not None and customer.can_sign_in():
        token = make_reset_token(app.config["SECRET_KEY"], customer)
        link = url_for("reset_password", token=token, _external=True)
        was_sent = send_password_reset_email(customer, link)
        if not was_sent and (app.config["SHOW_RESET_LINKS"] or app.debug):
            demo_link = link
    # The same answer is shown whether or not the account exists.
    return render_template("forgot_password.html", sent=True, demo_link=demo_link)


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    payload = read_reset_token(app.config["SECRET_KEY"], token)
    customer = get_db().get(Customer, payload["id"]) if payload else None
    if (
        customer is None
        or not customer.can_sign_in()
        or customer.password_hash[-16:] != payload["sig"]
    ):
        flash(
            "That password reset link is invalid or has expired. Please request a new one.",
            "danger",
        )
        return redirect(url_for("forgot_password"), code=303)

    if request.method == "GET":
        return render_template("reset_password.html", token=token, errors={})

    try:
        form = PasswordResetForm(
            password=request.form.get("password", ""),
            confirm_password=request.form.get("confirm_password", ""),
        )
    except ValidationError as error:
        return (
            render_template(
                "reset_password.html", token=token, errors=form_errors(error)
            ),
            422,
        )
    customer.set_password(form.password)
    get_db().commit()
    flash("Your password was changed. Please log in.", "success")
    return redirect(url_for("login"), code=303)


@app.route("/account")
@customer_required
def profile():
    return render_template("account/profile.html", customer=current_customer())


@app.route("/account/edit", methods=["GET", "POST"])
@customer_required
def profile_edit():
    customer = current_customer()
    if request.method == "GET":
        return render_template(
            "account/profile_edit.html", customer=customer, form={}, errors={}
        )

    values = {
        "full_name": request.form.get("full_name", ""),
        "email": request.form.get("email", "").strip().lower(),
        "shipping_address": request.form.get("shipping_address", ""),
    }
    errors = {}
    form = None
    try:
        form = ProfileForm(**values)
    except ValidationError as error:
        errors = form_errors(error)
    if form is not None and email_in_use(str(form.email).lower(), customer.id):
        errors["email"] = "Another account already uses this email."
    if errors:
        return (
            render_template(
                "account/profile_edit.html",
                customer=customer,
                form=values,
                errors=errors,
            ),
            422,
        )

    customer.full_name = form.full_name
    customer.email = str(form.email).lower()
    customer.shipping_address = form.shipping_address
    get_db().commit()
    session["customer_name"] = customer.full_name
    flash("Your profile was updated.", "success")
    return redirect(url_for("profile"), code=303)


@app.route("/account/orders")
@customer_required
def order_history():
    customer = current_customer()
    orders = get_db().scalars(
        select(Order)
        .where(Order.customer_id == customer.id)
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).all()
    return render_template("account/orders.html", orders=orders)


@app.route("/account/orders/<int:order_id>")
@customer_required
def order_detail(order_id):
    order = find_or_404(Order, order_id)
    if order.customer_id != current_customer().id:
        # FR-SEC-04: changing the number in the URL must not reveal
        # another customer's order.
        abort(403)
    return render_template("account/order_detail.html", order=order)


# ---------------------------------------------------------------------------
# Wishlist (FR-WISH-01 .. FR-WISH-03)
# ---------------------------------------------------------------------------


def customer_wishlist(customer, create=False):
    wishlist = customer.wishlist
    if wishlist is None and create:
        wishlist = Wishlist(customer=customer)
        get_db().add(wishlist)
    return wishlist


@app.route("/wishlist")
@customer_required
def view_wishlist():
    wishlist = customer_wishlist(current_customer())
    items = (
        sorted(wishlist.items, key=lambda item: (item.added_at, item.id), reverse=True)
        if wishlist
        else []
    )
    return render_template("wishlist.html", items=items)


@app.route("/wishlist/items/<int:product_id>", methods=["POST"])
def add_to_wishlist(product_id):
    customer = current_customer()
    if customer is None:
        # UC-14 3a: ask the shopper to log in first.
        flash("Please log in to save products to your wishlist.", "warning")
        return redirect(
            url_for("login", next=url_for("product_detail", product_id=product_id)),
            code=303,
        )
    product = get_db().get(Product, product_id)
    if product is None or not product.is_available():
        flash("Sorry, that product is no longer available.", "danger")
        return redirect_back("catalog")

    if customer_wishlist(customer, create=True).add_product(product.id):
        get_db().commit()
        flash(f"Saved {product.name} to your wishlist.", "success")
    else:
        # UC-14 4a: no duplicates.
        flash(f"{product.name} is already in your wishlist.", "info")
    return redirect_back("product_detail", product_id=product.id)


@app.route("/wishlist/items/<int:product_id>/remove", methods=["POST"])
@customer_required
def remove_from_wishlist(product_id):
    wishlist = customer_wishlist(current_customer())
    if wishlist is not None and wishlist.remove(product_id):
        get_db().commit()
        flash("Product removed from your wishlist.", "success")
    else:
        # UC-16 5a: the product was already gone.
        flash("That product is no longer in your wishlist.", "info")
    return redirect_back("view_wishlist")


# ---------------------------------------------------------------------------
# Administrator: login, products and categories (FR-ADM-01 .. FR-ADM-06)
# ---------------------------------------------------------------------------


@app.route("/admin/login")
def admin_login_page():
    return render_template("admin/login.html")


@app.route("/admin/login", methods=["POST"])
def admin_login():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    admin = get_db().scalar(select(Admin).where(Admin.username == username))
    if admin and admin.check_password(password):
        start_admin_session(admin)
        flash("Welcome to the admin area.", "success")
        return redirect(url_for("admin_dashboard"), code=303)
    flash("Invalid username or password.", "danger")
    return redirect(url_for("admin_login_page"), code=303)


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    session.clear()
    new_csrf_token()
    flash("You have been logged out.", "success")
    return redirect(url_for("catalog"), code=303)


@app.route("/admin")
@admin_required
def admin_dashboard():
    products = get_db().scalars(select(Product).order_by(Product.name)).all()
    return render_template("admin/dashboard.html", products=products)


def product_form_page(product=None, values=None, errors=None):
    categories = get_db().scalars(select(Category).order_by(Category.name)).all()
    return (
        render_template(
            "admin/product_form.html",
            product=product,
            categories=categories,
            form=values or {},
            errors=errors or {},
        ),
        422 if errors else 200,
    )


def validate_product(values):
    try:
        form, errors = ProductForm(**values), {}
    except ValidationError as error:
        form, errors = None, form_errors(error)
    category_id = str(values["category_id"])
    if "category_id" not in errors and not (
        category_id.isdigit() and get_db().get(Category, int(category_id)) is not None
    ):
        errors["category_id"] = "Choose an existing category."
    return form, errors


def product_form_values():
    return {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "price": request.form.get("price", ""),
        "image_url": request.form.get("image_url", ""),
        "category_id": request.form.get("category_id", ""),
        "is_active": request.form.get("is_active") == "on",
    }


@app.route("/admin/products/new")
@admin_required
def admin_product_new_page():
    return product_form_page()


@app.route("/admin/products/new", methods=["POST"])
@admin_required
def admin_product_new():
    values = product_form_values()
    form, errors = validate_product(values)
    if errors:
        return product_form_page(values=values, errors=errors)
    get_db().add(Product(**form.model_dump()))
    get_db().commit()
    flash("Product created.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/products/<int:product_id>/edit")
@admin_required
def admin_product_edit_page(product_id):
    return product_form_page(product=find_or_404(Product, product_id))


@app.route("/admin/products/<int:product_id>/edit", methods=["POST"])
@admin_required
def admin_product_edit(product_id):
    product = find_or_404(Product, product_id)
    values = product_form_values()
    form, errors = validate_product(values)
    if errors:
        return product_form_page(product=product, values=values, errors=errors)
    for field, value in form.model_dump().items():
        setattr(product, field, value)
    get_db().commit()
    flash("Product updated.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/products/<int:product_id>/toggle", methods=["POST"])
@admin_required
def admin_product_toggle(product_id):
    """FR-ADM-05: show or hide a product in the store."""
    product = find_or_404(Product, product_id)
    product.is_active = not product.is_active
    get_db().commit()
    state = "shown in" if product.is_active else "hidden from"
    flash(f"{product.name} is now {state} the catalog.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/products/<int:product_id>/delete")
@admin_required
def admin_product_delete_page(product_id):
    """FR-ADM-04: ask "Are you sure?" before a product is deleted."""
    return render_template(
        "admin/product_delete.html", product=find_or_404(Product, product_id)
    )


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_product_delete(product_id):
    product = find_or_404(Product, product_id)
    if request.form.get("confirm") != "yes":
        return redirect(
            url_for("admin_product_delete_page", product_id=product.id), code=303
        )
    database = get_db()
    # Past orders keep their own copy of the product name and price.
    database.execute(delete(CartItem).where(CartItem.product_id == product.id))
    database.execute(delete(WishlistItem).where(WishlistItem.product_id == product.id))
    database.delete(product)
    database.commit()
    flash("Product deleted.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/categories")
@admin_required
def admin_categories():
    categories = get_db().scalars(select(Category).order_by(Category.name)).all()
    return render_template("admin/categories.html", categories=categories)


def clean_category_name():
    try:
        return CategoryForm(name=request.form.get("name", "")).name, None
    except ValidationError as error:
        return None, form_errors(error).get("name", "Enter a category name.")


@app.route("/admin/categories", methods=["POST"])
@admin_required
def admin_category_new():
    clean_name, problem = clean_category_name()
    if problem:
        flash(problem, "danger")
    elif get_db().scalar(select(Category).where(Category.name == clean_name)):
        flash("That category already exists.", "danger")
    else:
        get_db().add(Category(name=clean_name))
        get_db().commit()
        flash("Category created.", "success")
    return redirect(url_for("admin_categories"), code=303)


@app.route("/admin/categories/<int:category_id>/rename", methods=["POST"])
@admin_required
def admin_category_rename(category_id):
    category = find_or_404(Category, category_id)
    clean_name, problem = clean_category_name()
    duplicate = clean_name and get_db().scalar(
        select(Category).where(Category.name == clean_name, Category.id != category.id)
    )
    if problem or duplicate:
        flash(problem or "Enter a unique category name.", "danger")
    else:
        category.rename(clean_name)
        get_db().commit()
        flash("Category renamed.", "success")
    return redirect(url_for("admin_categories"), code=303)


@app.route("/admin/categories/<int:category_id>/delete")
@admin_required
def admin_category_delete_page(category_id):
    return render_template(
        "admin/category_delete.html", category=find_or_404(Category, category_id)
    )


@app.route("/admin/categories/<int:category_id>/delete", methods=["POST"])
@admin_required
def admin_category_delete(category_id):
    category = find_or_404(Category, category_id)
    if category.products:
        flash("Move or delete this category's products first.", "danger")
    elif request.form.get("confirm") != "yes":
        return redirect(
            url_for("admin_category_delete_page", category_id=category.id), code=303
        )
    else:
        get_db().delete(category)
        get_db().commit()
        flash("Category deleted.", "success")
    return redirect(url_for("admin_categories"), code=303)


# ---------------------------------------------------------------------------
# Administrator: customer accounts (FR-ADM-08 .. FR-ADM-10)
# ---------------------------------------------------------------------------


@app.route("/admin/customers")
@admin_required
def admin_customers():
    database = get_db()
    customers = database.scalars(
        select(Customer).order_by(func.lower(Customer.full_name), Customer.id)
    ).all()
    order_counts = dict(
        database.execute(
            select(Order.customer_id, func.count(Order.id))
            .where(Order.customer_id.is_not(None))
            .group_by(Order.customer_id)
        ).all()
    )
    return render_template(
        "admin/customers.html", customers=customers, order_counts=order_counts
    )


def customer_form_page(customer=None, values=None, errors=None):
    return (
        render_template(
            "admin/customer_form.html",
            customer=customer,
            form=values or {},
            errors=errors or {},
        ),
        422 if errors else 200,
    )


def validate_customer_form(customer=None):
    values = {
        "full_name": request.form.get("full_name", ""),
        "email": request.form.get("email", "").strip().lower(),
        "shipping_address": request.form.get("shipping_address", ""),
        "password": request.form.get("password", ""),
    }
    form, errors = None, {}
    try:
        form = AdminCustomerForm(**values, password_required=customer is None)
    except ValidationError as error:
        errors = form_errors(error)
    if "email" not in errors and email_in_use(
        values["email"], customer.id if customer else None
    ):
        errors["email"] = "An account with this email already exists."
    return form, dict(values, password=""), errors


@app.route("/admin/customers/new", methods=["GET", "POST"])
@admin_required
def admin_customer_new():
    if request.method == "GET":
        return customer_form_page()
    form, values, errors = validate_customer_form()
    if errors:
        return customer_form_page(values=values, errors=errors)
    customer = Customer(
        full_name=form.full_name,
        email=str(form.email).lower(),
        shipping_address=form.shipping_address,
    )
    customer.set_password(form.password)
    get_db().add(customer)
    get_db().commit()
    flash("Customer account created.", "success")
    return redirect(url_for("admin_customers"), code=303)


@app.route("/admin/customers/<int:customer_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_customer_edit(customer_id):
    customer = find_or_404(Customer, customer_id)
    if request.method == "GET":
        return customer_form_page(customer=customer)
    form, values, errors = validate_customer_form(customer)
    if errors:
        return customer_form_page(customer=customer, values=values, errors=errors)
    customer.full_name = form.full_name
    customer.email = str(form.email).lower()
    customer.shipping_address = form.shipping_address
    if form.password:
        customer.set_password(form.password)
    get_db().commit()
    flash("Customer account updated.", "success")
    return redirect(url_for("admin_customers"), code=303)


@app.route("/admin/customers/<int:customer_id>/status", methods=["POST"])
@admin_required
def admin_customer_status(customer_id):
    """FR-ADM-09: enable or disable an account (also re-enables a deleted one)."""
    customer = find_or_404(Customer, customer_id)
    action = request.form.get("action", "")
    if action == "disable" and customer.status == CUSTOMER_ACTIVE:
        customer.status = CUSTOMER_DISABLED
        flash(f"{customer.full_name}'s account was disabled. They can no longer log in.", "success")
    elif action == "enable" and customer.status in (CUSTOMER_DISABLED, CUSTOMER_DELETED):
        customer.status = CUSTOMER_ACTIVE
        flash(f"{customer.full_name}'s account was enabled.", "success")
    else:
        flash("That change is not available for this account.", "danger")
    get_db().commit()
    return redirect(url_for("admin_customers"), code=303)


@app.route("/admin/customers/<int:customer_id>/delete")
@admin_required
def admin_customer_delete_page(customer_id):
    customer = find_or_404(Customer, customer_id)
    order_count = get_db().scalar(
        select(func.count(Order.id)).where(Order.customer_id == customer.id)
    )
    return render_template(
        "admin/customer_delete.html", customer=customer, order_count=order_count
    )


@app.route("/admin/customers/<int:customer_id>/delete", methods=["POST"])
@admin_required
def admin_customer_delete(customer_id):
    """FR-ADM-10: a soft delete. The row and its orders stay in the database."""
    customer = find_or_404(Customer, customer_id)
    if request.form.get("confirm") != "yes":
        return redirect(
            url_for("admin_customer_delete_page", customer_id=customer.id), code=303
        )
    customer.status = CUSTOMER_DELETED
    get_db().commit()
    flash(
        f"{customer.full_name}'s account was deactivated. Their past orders were kept.",
        "success",
    )
    return redirect(url_for("admin_customers"), code=303)


# ---------------------------------------------------------------------------
# Administrator: orders (FR-ADM-11 .. FR-ADM-13)
# ---------------------------------------------------------------------------


@app.route("/admin/orders")
@admin_required
def admin_orders():
    status = request.args.get("status", "")
    customer_id = request.args.get("customer", type=int)
    query = select(Order).order_by(Order.created_at.desc(), Order.id.desc())
    if status in ORDER_STATUSES:
        query = query.where(Order.status == status)
    else:
        status = ""
    customer = None
    if customer_id:
        customer = get_db().get(Customer, customer_id)
        query = query.where(Order.customer_id == customer_id)
    return render_template(
        "admin/orders.html",
        orders=get_db().scalars(query).all(),
        statuses=ORDER_STATUSES,
        selected_status=status,
        customer=customer,
    )


@app.route("/admin/orders/<int:order_id>")
@admin_required
def admin_order_detail(order_id):
    return render_template(
        "admin/order_detail.html", order=find_or_404(Order, order_id)
    )


@app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
@admin_required
def admin_order_status(order_id):
    order = find_or_404(Order, order_id)
    new_status = request.form.get("status", "")
    if order.change_status(new_status):
        get_db().commit()
        flash(f"Order #{order.id} is now {order.status}.", "success")
    else:
        flash("That status change is not allowed for this order.", "danger")
    return redirect(url_for("admin_order_detail", order_id=order.id), code=303)


# ---------------------------------------------------------------------------
# Error pages
# ---------------------------------------------------------------------------


@app.errorhandler(400)
def bad_request(error):
    return (
        render_template(
            "error.html",
            code=400,
            title="That form could not be submitted",
            text="The page was open for too long or the form was not valid. "
            "Go back, refresh the page and try again.",
        ),
        400,
    )


@app.errorhandler(403)
def access_denied(error):
    return (
        render_template(
            "error.html",
            code=403,
            title="Access denied",
            text="You do not have permission to view this page.",
        ),
        403,
    )


@app.errorhandler(404)
def not_found(error):
    return render_template("404.html"), 404


@app.errorhandler(500)
def server_error(error):
    return (
        render_template(
            "error.html",
            code=500,
            title="Something went wrong",
            text="The problem is on our side. Please try again in a moment.",
        ),
        500,
    )
