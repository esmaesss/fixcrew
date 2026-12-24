import pytest

from shop.cart import Cart
from shop.db import connect
from shop.orders import OutOfStock, place_order


def test_sum_with_shipping():
    cart = Cart()
    cart.add(1, 2_000, 2)
    assert cart.getSum() == 4_500


def test_failed_order_changes_nothing():
    connection = connect(":memory:")
    connection.execute("INSERT INTO users VALUES(1, 'a@example.com', 'customer')")
    connection.execute("INSERT INTO products VALUES(1, 'Tea', 300, 5), (2, 'Mug', 900, 0)")
    cart = Cart()
    cart.add(1, 300)
    cart.add(2, 900)
    with pytest.raises(OutOfStock):
        place_order(connection, 1, cart)
    assert connection.execute("SELECT stock FROM products WHERE id = 1").fetchone()["stock"] == 5
    assert connection.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
