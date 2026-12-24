from flask import Flask, abort, g, jsonify, render_template, request, session

from shop.auth import is_owner, role_required
from shop.cart import Cart
from shop.db import connect
from shop.orders import OutOfStock, cancel_order, place_order

app = Flask(__name__, static_folder="../static", template_folder="../templates")
app.secret_key = "only-for-the-example"


@app.before_request
def load_user():
    g.db = connect()
    g.user = None
    if "user_id" in session:
        g.user = g.db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()


@app.get("/")
def home():
    products = g.db.execute("SELECT * FROM products WHERE stock > 0").fetchall()
    return render_template("home.html", products=products)


@app.post("/api/orders")
@role_required("customer")
def create_order():
    cart = Cart()
    for item in request.get_json()["items"]:
        product = g.db.execute("SELECT * FROM products WHERE id = ?", (item["id"],)).fetchone()
        if product is None:
            abort(404)
        cart.add(product["id"], product["price"], int(item["quantity"]))
    try:
        order_id = place_order(g.db, g.user["id"], cart)
    except OutOfStock:
        return jsonify(error="out of stock"), 409
    return jsonify(id=order_id), 201


@app.get("/dashboard")
@role_required("staff")
def dashboard():
    orders = g.db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 50").fetchall()
    products = g.db.execute("SELECT * FROM products").fetchall()
    return render_template("dashboard.html", orders=orders, products=products, user=g.user)


@app.delete("/api/orders/<int:order_id>")
@role_required("staff")
def delete_order(order_id):
    cancel_order(g.db, order_id)
    return "", 204


@app.delete("/api/users/<int:user_id>")
@role_required("staff")
def delete_user(user_id):
    if not is_owner(g.user):
        abort(403)
    g.db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return "", 204
