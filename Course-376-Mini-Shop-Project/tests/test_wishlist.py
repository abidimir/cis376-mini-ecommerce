"""Wishlist: FR-WISH-01 .. FR-WISH-03."""

from sqlalchemy import func, select

from mini_shop.models import Product, WishlistItem

from helpers import OTHER_EMAIL, OTHER_PASSWORD, login, post, text


def saved_count(database_factory):
    with database_factory() as database:
        return database.scalar(select(func.count(WishlistItem.id)))


def test_guest_is_sent_to_login(client, database_factory):
    response = post(client, "/wishlist/items/1")
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/products/1"
    assert saved_count(database_factory) == 0

    response = client.get("/wishlist")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_customer_can_save_and_view_a_product(client):
    login(client)
    response = post(client, "/wishlist/items/2", follow_redirects=True)
    assert "Saved Blue Mug to your wishlist." in text(response)
    html = text(client.get("/wishlist"))
    assert "Blue Mug" in html and "$5.50" in html
    assert "Remove from wishlist" in text(client.get("/products/2"))


def test_saving_twice_does_not_create_a_duplicate(client, database_factory):
    login(client)
    post(client, "/wishlist/items/2")
    response = post(client, "/wishlist/items/2", follow_redirects=True)
    assert "Blue Mug is already in your wishlist." in text(response)
    assert saved_count(database_factory) == 1


def test_customer_can_remove_a_product(client, database_factory):
    login(client)
    post(client, "/wishlist/items/2")
    response = post(client, "/wishlist/items/2/remove", follow_redirects=True)
    assert "Product removed from your wishlist." in text(response)
    assert saved_count(database_factory) == 0
    assert "Your wishlist is empty." in text(client.get("/wishlist"))


def test_removing_a_product_that_is_already_gone(client):
    login(client)
    response = post(client, "/wishlist/items/2/remove", follow_redirects=True)
    assert "That product is no longer in your wishlist." in text(response)


def test_inactive_product_cannot_be_saved(client, database_factory):
    login(client)
    post(client, "/wishlist/items/4")
    assert saved_count(database_factory) == 0


def test_wishlists_are_private_to_each_customer(client, other_client):
    login(client)
    post(client, "/wishlist/items/1")
    login(other_client, OTHER_EMAIL, OTHER_PASSWORD)
    assert "Your wishlist is empty." in text(other_client.get("/wishlist"))


def test_wishlist_marks_products_that_were_hidden_later(client, database_factory):
    login(client)
    post(client, "/wishlist/items/2")
    with database_factory() as database:
        database.get(Product, 2).is_active = False
        database.commit()
    html = text(client.get("/wishlist"))
    assert "Blue Mug" in html
    assert "No longer available" in html
