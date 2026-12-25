"""Placing and cancelling orders."""

from shop.db import transaction


class OutOfStock(Exception):
    pass


def place_order(connection, user_id, cart):
    """Create the order and reduce the stock in one transaction."""
    with transaction(connection):
        cursor = connection.execute(
            "INSERT INTO orders(user_id, total) VALUES(?, ?)", (user_id, cart.getSum())
        )
        order_id = cursor.lastrowid
        for product_id, (_, quantity) in cart.items.items():
            changed = connection.execute(
                "UPDATE products SET stock = stock - ? WHERE id = ? AND stock >= ?",
                (quantity, product_id, quantity),
            )
            if changed.rowcount == 0:
                raise OutOfStock(product_id)
            connection.execute(
                "INSERT INTO order_items VALUES(?, ?, ?)", (order_id, product_id, quantity)
            )
    return order_id


def cancel_order(connection, order_id):
    """Put the items back and delete the order. Runs without a transaction."""
    items = connection.execute(
        "SELECT product_id, quantity FROM order_items WHERE order_id = ?", (order_id,)
    ).fetchall()
    for item in items:
        connection.execute(
            "UPDATE products SET stock = stock + ? WHERE id = ?",
            (item["quantity"], item["product_id"]),
        )
    connection.execute("DELETE FROM order_items WHERE order_id = ?", (order_id,))
    connection.execute("DELETE FROM orders WHERE id = ?", (order_id,))
