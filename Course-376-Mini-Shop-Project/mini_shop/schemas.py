"""Pydantic models keep form validation in Python.

Every form has a schema here. ``form_errors`` turns a Pydantic error into
one plain-language message per field so templates can show each message
next to the input that caused it (FR-ORD-02, FR-ACC-02, NFR-USE-02).
"""

import re
from datetime import date
from decimal import Decimal

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)


PASSWORD_MIN_LENGTH = 8


def _clean(value):
    return value.strip() if isinstance(value, str) else value


class CheckoutForm(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    address: str = Field(min_length=10, max_length=500)
    card_number: str
    card_expiry: str
    card_cvv: str

    @field_validator("name", "address", mode="before")
    @classmethod
    def strip_text(cls, value):
        return _clean(value)

    @field_validator("card_number", mode="before")
    @classmethod
    def check_card_number(cls, value):
        digits = re.sub(r"[\s-]", "", str(value or ""))
        if not digits:
            raise ValueError("Enter the card number.")
        if not digits.isdigit() or not 13 <= len(digits) <= 19:
            raise ValueError("Enter a card number with 13 to 19 digits.")
        if not _passes_luhn(digits):
            raise ValueError("That card number is not valid. Check the digits.")
        return digits

    @field_validator("card_expiry", mode="before")
    @classmethod
    def check_card_expiry(cls, value):
        text = str(value or "").strip()
        if not text:
            raise ValueError("Enter the expiry date as MM/YY.")
        match = re.fullmatch(r"(\d{2})\s*/\s*(\d{2})", text)
        if not match or not 1 <= int(match.group(1)) <= 12:
            raise ValueError("Enter the expiry date as MM/YY.")
        month, year = int(match.group(1)), 2000 + int(match.group(2))
        today = date.today()
        if (year, month) < (today.year, today.month):
            raise ValueError("This card has expired.")
        return f"{month:02d}/{year % 100:02d}"

    @field_validator("card_cvv", mode="before")
    @classmethod
    def check_card_cvv(cls, value):
        text = str(value or "").strip()
        if not re.fullmatch(r"\d{3,4}", text):
            raise ValueError("Enter the 3 or 4 digit security code.")
        return text


def _passes_luhn(digits: str) -> bool:
    total = 0
    for position, character in enumerate(reversed(digits)):
        number = int(character)
        if position % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


class ProductForm(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    price: Decimal = Field(ge=0, decimal_places=2, max_digits=10)
    image_url: str = Field(default="", max_length=2048)
    category_id: int = Field(gt=0)
    is_active: bool = True

    @field_validator("name", "description", "image_url", mode="before")
    @classmethod
    def strip_text(cls, value):
        return _clean(value)

    @field_validator("image_url")
    @classmethod
    def check_image_url(cls, value):
        # A web address, or a picture stored in this project's static folder.
        if value and not re.match(r"^(https?://|/static/)", value, re.IGNORECASE):
            raise ValueError("Enter a web address that starts with http:// or https://.")
        return value


class CategoryForm(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name", mode="before")
    @classmethod
    def strip_text(cls, value):
        return _clean(value)


class SignupForm(BaseModel):
    """Customer registration (FR-ACC-01, FR-ACC-02)."""

    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    shipping_address: str = Field(min_length=10, max_length=500)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=128)

    @field_validator("full_name", "shipping_address", mode="before")
    @classmethod
    def strip_text(cls, value):
        return _clean(value)


class ProfileForm(BaseModel):
    """Customer profile update (FR-ACC-06)."""

    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    shipping_address: str = Field(min_length=10, max_length=500)

    @field_validator("full_name", "shipping_address", mode="before")
    @classmethod
    def strip_text(cls, value):
        return _clean(value)


class AdminCustomerForm(ProfileForm):
    """Admin create/update of a customer account (FR-ADM-08).

    The password is required when creating an account and optional when
    updating one (blank keeps the current password).
    """

    password: str = Field(default="", max_length=128)
    password_required: bool = True

    @model_validator(mode="after")
    def check_password(self):
        if self.password_required and not self.password:
            raise _field_error("password", "Enter a password for the new account.")
        if self.password and len(self.password) < PASSWORD_MIN_LENGTH:
            raise _field_error(
                "password",
                f"Password must be at least {PASSWORD_MIN_LENGTH} characters.",
            )
        return self


class PasswordResetForm(BaseModel):
    """New password chosen from a reset link (FR-ACC-07)."""

    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=128)
    confirm_password: str = ""

    @model_validator(mode="after")
    def passwords_match(self):
        if self.password != self.confirm_password:
            raise _field_error("confirm_password", "The two passwords do not match.")
        return self


class CartQuantityForm(BaseModel):
    quantity: int = Field(ge=1, le=99)


class FieldError(ValueError):
    """A validation problem that belongs to one named field."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field
        self.message = message


def _field_error(field, message):
    return FieldError(field, message)


FIELD_LABELS = {
    "name": "Name",
    "full_name": "Full name",
    "email": "Email",
    "address": "Delivery address",
    "shipping_address": "Shipping address",
    "password": "Password",
    "confirm_password": "Password confirmation",
    "card_number": "Card number",
    "card_expiry": "Expiry date",
    "card_cvv": "Security code",
    "description": "Description",
    "price": "Price",
    "image_url": "Image URL",
    "category_id": "Category",
    "quantity": "Quantity",
}


def form_errors(error: ValidationError) -> dict[str, str]:
    """Return one friendly message per invalid field."""
    messages: dict[str, str] = {}
    for item in error.errors():
        location = item.get("loc") or ()
        field = str(location[0]) if location else ""
        context = item.get("ctx") or {}
        original = context.get("error")
        if isinstance(original, FieldError):
            field, message = original.field, original.message
        else:
            message = _friendly_message(field, item)
        messages.setdefault(field or "form", message)
    return messages


def _friendly_message(field, item):
    label = FIELD_LABELS.get(field, field.replace("_", " ").capitalize())
    kind = item.get("type", "")
    context = item.get("ctx") or {}
    if field == "email":
        return "Enter a valid email address, like name@example.com."
    if kind == "missing":
        return f"{label} is required."
    if kind == "string_too_short":
        minimum = context.get("min_length", 1)
        if minimum <= 1 or not str(item.get("input") or "").strip():
            return f"{label} is required."
        return f"{label} must be at least {minimum} characters."
    if kind == "string_too_long":
        return f"{label} must be at most {context.get('max_length')} characters."
    if field == "price":
        return "Enter a price of 0.00 or more with at most two decimal places."
    if field == "category_id":
        return "Choose a category."
    if field == "quantity":
        return "Enter a quantity between 1 and 99."
    if kind == "value_error":
        message = str(item.get("msg", ""))
        return message.removeprefix("Value error, ") or f"{label} is not valid."
    return f"{label} is not valid."
