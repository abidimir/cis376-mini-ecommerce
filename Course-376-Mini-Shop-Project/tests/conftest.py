"""Shared fixtures: a fresh SQLite database and a Flask test client per test."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import mini_shop.main as main_module
from mini_shop.database import Base
from mini_shop.models import Admin, Category, Customer, Product

from helpers import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    CUSTOMER_EMAIL,
    CUSTOMER_PASSWORD,
    OTHER_EMAIL,
    OTHER_PASSWORD,
)


@pytest.fixture()
def database_factory(tmp_path):
    """Test data.

    Products: 1 "Test Product" $10.00, 2 "Blue Mug" $5.50,
    3 "Zebra Notebook" $7.25, 4 "Hidden Lamp" (not active).
    Categories: 1 "Test", 2 "Kitchen", 3 "Empty".
    Customers: 1 Pat, 2 Sam. Admin: admin.
    """
    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}",
        connect_args={"check_same_thread": False},
    )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    with factory() as database:
        test = Category(name="Test")
        kitchen = Category(name="Kitchen")
        database.add_all([test, kitchen, Category(name="Empty")])
        database.flush()
        database.add_all(
            [
                Product(name="Test Product", description="Example", price="10.00", category=test),
                Product(name="Blue Mug", description="Ceramic cup for coffee", price="5.50", category=kitchen),
                Product(name="Zebra Notebook", description="Striped paper pages", price="7.25", category=test),
                Product(name="Hidden Lamp", description="Not for sale", price="30.00", category=kitchen, is_active=False),
            ]
        )
        admin = Admin(username=ADMIN_USERNAME)
        admin.set_password(ADMIN_PASSWORD)
        database.add(admin)
        for name, email, password in (
            ("Pat Customer", CUSTOMER_EMAIL, CUSTOMER_PASSWORD),
            ("Sam Shopper", OTHER_EMAIL, OTHER_PASSWORD),
        ):
            customer = Customer(
                full_name=name,
                email=email,
                shipping_address="1 Main Street, Dearborn, MI",
            )
            customer.set_password(password)
            database.add(customer)
        database.commit()
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def app(database_factory, monkeypatch):
    monkeypatch.setattr(main_module, "SessionLocal", database_factory)
    main_module.app.config.update(TESTING=True, SECRET_KEY="test-secret-key")
    return main_module.app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def other_client(app):
    """A second browser, with its own separate session."""
    return app.test_client()
