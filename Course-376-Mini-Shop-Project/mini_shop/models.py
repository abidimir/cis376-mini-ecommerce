"""SQLAlchemy models for the Mini Shop database.

The classes follow the TO-BE class diagram (CD-01) and ER diagram (ER-01)
from Assignment 3: Admin, Customer, Cart, CartItem, Order, OrderItem,
Wishlist, WishlistItem, Product and Category.
"""

from datetime import UTC, datetime
from decimal import Decimal

from pwdlib import PasswordHash
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


password_hasher = PasswordHash.recommended()

# Customer account states (STM "Customer Account", FR-ADM-09, FR-ADM-10).
CUSTOMER_ACTIVE = "active"
CUSTOMER_DISABLED = "disabled"
CUSTOMER_DELETED = "deleted"
CUSTOMER_STATUSES = (CUSTOMER_ACTIVE, CUSTOMER_DISABLED, CUSTOMER_DELETED)

# Order states (STM "Order", FR-ADM-13). Orders only move forward.
ORDER_PLACED = "Placed"
ORDER_SHIPPED = "Shipped"
ORDER_COMPLETED = "Completed"
ORDER_STATUSES = (ORDER_PLACED, ORDER_SHIPPED, ORDER_COMPLETED)
ORDER_TRANSITIONS = {
    ORDER_PLACED: ORDER_SHIPPED,
    ORDER_SHIPPED: ORDER_COMPLETED,
    ORDER_COMPLETED: None,
}

MAX_ITEM_QUANTITY = 99


def utc_now():
    return datetime.now(UTC)


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    products: Mapped[list["Product"]] = relationship(back_populates="category")

    def rename(self, new_name: str):
        self.name = new_name.strip()


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    image_url: Mapped[str] = mapped_column(String(2048), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    category: Mapped[Category] = relationship(back_populates="products")

    def is_available(self) -> bool:
        """Only active products may be shown, added to a cart or ordered."""
        return bool(self.is_active)


class Admin(Base):
    __tablename__ = "admins"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    def set_password(self, password: str):
        self.password_hash = password_hasher.hash(password)

    def check_password(self, password: str):
        return password_hasher.verify(password, self.password_hash)


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(
        String(254), unique=True, nullable=False, index=True
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    shipping_address: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(
        String(12), default=CUSTOMER_ACTIVE, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    cart: Mapped["Cart | None"] = relationship(
        back_populates="customer", uselist=False, cascade="all, delete-orphan"
    )
    wishlist: Mapped["Wishlist | None"] = relationship(
        back_populates="customer", uselist=False, cascade="all, delete-orphan"
    )
    orders: Mapped[list["Order"]] = relationship(back_populates="customer")

    def set_password(self, password: str):
        self.password_hash = password_hasher.hash(password)

    def check_password(self, password: str):
        return password_hasher.verify(password, self.password_hash)

    def can_sign_in(self) -> bool:
        """Only active accounts may log in (UC-2, FR-ADM-09, FR-ADM-10)."""
        return self.status == CUSTOMER_ACTIVE


class Cart(Base):
    """The persistent cart of one registered customer (FR-CART-06)."""

    __tablename__ = "carts"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id"), unique=True, nullable=False
    )
    customer: Mapped[Customer] = relationship(back_populates="cart")
    items: Mapped[list["CartItem"]] = relationship(
        back_populates="cart", cascade="all, delete-orphan"
    )

    def find_item(self, product_id: int):
        for item in self.items:
            if item.product_id == product_id:
                return item
        return None

    def add_product(self, product_id: int, quantity: int = 1):
        """Add a product, increasing the quantity if it is already in the cart."""
        item = self.find_item(product_id)
        if item is None:
            item = CartItem(product_id=product_id, quantity=0)
            self.items.append(item)
        item.change_quantity(item.quantity + quantity)
        return item

    def merge_guest_items(self, guest_items: dict[int, int]):
        """Combine a guest cart into this cart (FR-CART-07, UC-10).

        Matching products have their quantities added together instead of
        creating a duplicate line.
        """
        for product_id, quantity in guest_items.items():
            if quantity > 0:
                self.add_product(product_id, quantity)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("cart_id", "product_id", name="uq_cart_item_product"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(default=1, nullable=False)
    cart: Mapped[Cart] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()

    def change_quantity(self, quantity: int):
        self.quantity = max(1, min(int(quantity), MAX_ITEM_QUANTITY))


class Wishlist(Base):
    """One wishlist per registered customer (FR-WISH-01..03)."""

    __tablename__ = "wishlists"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id"), unique=True, nullable=False
    )
    customer: Mapped[Customer] = relationship(back_populates="wishlist")
    items: Mapped[list["WishlistItem"]] = relationship(
        back_populates="wishlist", cascade="all, delete-orphan"
    )

    def find_item(self, product_id: int):
        for item in self.items:
            if item.product_id == product_id:
                return item
        return None

    def add_product(self, product_id: int) -> bool:
        """Save a product. Returns False when it was already saved."""
        if self.find_item(product_id) is not None:
            return False
        self.items.append(WishlistItem(product_id=product_id))
        return True

    def remove(self, product_id: int) -> bool:
        """Remove a product. Returns False when it was not on the wishlist."""
        item = self.find_item(product_id)
        if item is None:
            return False
        self.items.remove(item)
        return True


class WishlistItem(Base):
    __tablename__ = "wishlist_items"
    __table_args__ = (
        UniqueConstraint("wishlist_id", "product_id", name="uq_wishlist_item_product"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    wishlist_id: Mapped[int] = mapped_column(ForeignKey("wishlists.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    wishlist: Mapped[Wishlist] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    # Empty for guest orders. Kept when the customer account is deactivated
    # so order history is never lost (FR-ADM-10, NFR-DATA-02).
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id"), nullable=True, index=True
    )
    customer_name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default=ORDER_PLACED, nullable=False)
    # One checkout form can create at most one order (FR-ORD-06).
    checkout_token: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    customer: Mapped[Customer | None] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")

    def confirm(self):
        """Fix the order total from its items and mark the order as placed."""
        self.total = sum((item.line_total for item in self.items), Decimal("0.00"))
        self.status = ORDER_PLACED

    @property
    def next_status(self):
        return ORDER_TRANSITIONS.get(self.status)

    def change_status(self, new_status: str) -> bool:
        """Move the order to the next state. Returns False if not allowed."""
        if new_status != self.next_status:
            return False
        self.status = new_status
        return True


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    # A copy of the product at the time of purchase. There is no foreign key
    # on purpose: the order must stay correct after the product is deleted.
    product_id: Mapped[int] = mapped_column(nullable=False)
    product_name: Mapped[str] = mapped_column(String(200), nullable=False)
    quantity: Mapped[int] = mapped_column(nullable=False)
    price_at_purchase: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    order: Mapped[Order] = relationship(back_populates="items")

    @property
    def line_total(self):
        return self.price_at_purchase * self.quantity
