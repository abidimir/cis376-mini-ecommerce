"""Small helpers used by the routes: mock payment and password-reset email.

Neither helper talks to a real payment provider. The checkout is a mock
checkout (Assignment 3 design review): no money is ever collected and card
details are never stored.
"""

import logging
import os
import smtplib
from dataclasses import dataclass
from decimal import Decimal
from email.message import EmailMessage

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


logger = logging.getLogger("mini_shop")

# Published test numbers. Any other number is refused so that nobody is
# invited to type a real card into the mock checkout.
MOCK_CARD_APPROVED = "4242424242424242"
MOCK_CARD_DECLINED = "4000000000000002"

RESET_TOKEN_MAX_AGE_SECONDS = 60 * 60  # reset links work for one hour
_RESET_SALT = "customer-password-reset"


@dataclass
class PaymentResult:
    approved: bool
    message: str = ""


class MockPaymentGateway:
    """Stands in for the PaymentGateway lifeline in the checkout sequence."""

    def process_payment(self, total: Decimal, card_number: str) -> PaymentResult:
        if card_number == MOCK_CARD_APPROVED:
            return PaymentResult(approved=True)
        if card_number == MOCK_CARD_DECLINED:
            return PaymentResult(
                approved=False,
                message="The mock payment was declined. Try the approved test card.",
            )
        return PaymentResult(
            approved=False,
            message=(
                "This is a mock checkout. Use the test card 4242 4242 4242 4242 "
                "- real cards are not accepted."
            ),
        )


def make_reset_token(secret_key: str, customer) -> str:
    """Sign a reset token that stops working once the password changes."""
    serializer = URLSafeTimedSerializer(secret_key, salt=_RESET_SALT)
    return serializer.dumps({"id": customer.id, "sig": customer.password_hash[-16:]})


def read_reset_token(secret_key: str, token: str):
    """Return the token payload, or None when it is invalid or expired."""
    serializer = URLSafeTimedSerializer(secret_key, salt=_RESET_SALT)
    try:
        payload = serializer.loads(token, max_age=RESET_TOKEN_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or "id" not in payload or "sig" not in payload:
        return None
    return payload


def send_password_reset_email(customer, reset_link: str) -> bool:
    """Email the reset instructions (FR-ACC-07).

    Uses the SMTP server from the environment when one is configured
    (SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, MAIL_FROM).
    Without one the message is written to the application log so the
    feature can still be demonstrated locally. Returns True when an email
    was actually sent.
    """
    body = (
        f"Hello {customer.full_name},\n\n"
        "We received a request to reset your Mini Shop password.\n"
        f"Open this link within one hour to choose a new password:\n\n{reset_link}\n\n"
        "If you did not ask for this, you can ignore this email.\n"
    )
    host = os.getenv("SMTP_HOST", "")
    if not host:
        logger.info("Password reset email for %s:\n%s", customer.email, body)
        return False

    message = EmailMessage()
    message["Subject"] = "Reset your Mini Shop password"
    message["From"] = os.getenv("MAIL_FROM", "no-reply@mini-shop.local")
    message["To"] = customer.email
    message.set_content(body)
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=10) as smtp:
            smtp.starttls()
            username = os.getenv("SMTP_USERNAME", "")
            if username:
                smtp.login(username, os.getenv("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send the password reset email.")
        return False
    return True
