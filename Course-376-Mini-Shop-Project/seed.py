"""Create the database tables and a small set of demonstration data.

Run ``python seed.py`` once after installing the project. Running it again
is safe: existing rows are left alone. ``python seed.py --reset`` drops
every table first, which is needed after a model change because this
project has no migration tool.
"""

import os
import sys

from sqlalchemy import select

from mini_shop.database import DATABASE_URL, Base, SessionLocal, engine
from mini_shop.models import Admin, Category, Customer, Product


CATEGORIES = ("Books", "Home", "Technology")

# (name, description, price, category, image, shown in catalog)
PRODUCTS = (
    ("Python Pocket Guide", "A compact reference for Python fundamentals.", "18.99", "Books", "book.svg", True),
    ("Software Engineering Handbook", "Requirements, design, testing and teamwork in one practical volume.", "42.00", "Books", "book.svg", True),
    ("Database Design Workbook", "Step-by-step exercises for ER diagrams, keys and normalization.", "24.50", "Books", "book.svg", True),
    ("Lined Study Notebook", "A 200-page notebook with a lay-flat spine for lecture notes.", "6.75", "Books", "book.svg", True),
    ("Desk Plant", "A low-maintenance plant for a study space.", "12.50", "Home", "home.svg", True),
    ("Ceramic Coffee Mug", "A sturdy 12 oz mug that keeps coffee warm through long study sessions.", "9.99", "Home", "home.svg", True),
    ("Desk Organizer", "A bamboo organizer with five compartments for pens, notes and cables.", "21.00", "Home", "home.svg", True),
    ("Reusable Water Bottle", "A leak-proof 24 oz stainless steel bottle.", "15.25", "Home", "home.svg", True),
    ("USB-C Study Lamp", "An adjustable lamp with three brightness levels.", "27.00", "Technology", "tech.svg", True),
    ("Wireless Mouse", "A quiet, comfortable mouse with a rechargeable battery.", "19.50", "Technology", "tech.svg", True),
    ("Laptop Stand", "A folding aluminium stand that raises a laptop to eye level.", "34.99", "Technology", "tech.svg", True),
    ("Noise-Reducing Headphones", "Over-ear headphones for a quiet place to study anywhere.", "59.00", "Technology", "tech.svg", True),
    # Hidden products stay in the database but are not shown in the store (FR-ADM-05).
    ("Graphing Calculator (coming soon)", "Hidden until stock arrives.", "89.00", "Technology", "tech.svg", False),
)

DEFAULT_ADMIN_PASSWORD = "changeme"
DEMO_CUSTOMER_EMAIL = "demo@example.com"
DEFAULT_DEMO_CUSTOMER_PASSWORD = "demo-password"


def create_tables(reset=False):
    if DATABASE_URL.startswith("sqlite:///./instance"):
        os.makedirs("instance", exist_ok=True)
    if reset:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def seed_data(session_factory=SessionLocal):
    """Add the sample rows that are missing. Returns nothing."""
    with session_factory() as database:
        categories = {}
        for name in CATEGORIES:
            category = database.scalar(select(Category).where(Category.name == name))
            if category is None:
                category = Category(name=name)
                database.add(category)
            categories[name] = category
        database.flush()

        if database.scalar(select(Product).limit(1)) is None:
            for name, description, price, category, image, is_active in PRODUCTS:
                database.add(
                    Product(
                        name=name,
                        description=description,
                        price=price,
                        category=categories[category],
                        image_url=f"/static/products/{image}",
                        is_active=is_active,
                    )
                )

        if database.scalar(select(Admin).where(Admin.username == "admin")) is None:
            admin = Admin(username="admin")
            admin.set_password(os.getenv("ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD)
            database.add(admin)

        demo = database.scalar(
            select(Customer).where(Customer.email == DEMO_CUSTOMER_EMAIL)
        )
        if demo is None:
            demo = Customer(
                full_name="Demo Customer",
                email=DEMO_CUSTOMER_EMAIL,
                shipping_address="4901 Evergreen Road, Dearborn, MI 48128",
            )
            demo.set_password(
                os.getenv("DEMO_CUSTOMER_PASSWORD") or DEFAULT_DEMO_CUSTOMER_PASSWORD
            )
            database.add(demo)
        database.commit()


def seed(reset=False):
    create_tables(reset=reset)
    seed_data()
    print("Sample data created.")
    if os.getenv("ADMIN_PASSWORD"):
        print("Administrator: admin (password taken from ADMIN_PASSWORD)")
    else:
        print(f"Development admin: admin / {DEFAULT_ADMIN_PASSWORD}")
    if os.getenv("DEMO_CUSTOMER_PASSWORD"):
        print(f"Demo customer: {DEMO_CUSTOMER_EMAIL} (password taken from DEMO_CUSTOMER_PASSWORD)")
    else:
        print(f"Demo customer: {DEMO_CUSTOMER_EMAIL} / {DEFAULT_DEMO_CUSTOMER_PASSWORD}")
    print("Change these passwords before using the app outside local development.")


if __name__ == "__main__":
    seed(reset="--reset" in sys.argv[1:])
