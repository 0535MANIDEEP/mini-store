"""Mini store API: products, cart orders, SQLite storage.

Python standard library only. Run: python api.py (http://127.0.0.1:8000)

Endpoints:
  GET  /products          list products
  GET  /products/<id>     one product
  GET  /orders            list orders
  GET  /orders/<id>       one order with its items
  POST /orders            body {"items": [{"product_id": 1, "quantity": 2}]}

Prices are always read from the database, never from the client.
Stock is checked and decremented inside one transaction.
"""

import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATABASE = "store.db"
PRODUCT_ROUTE = re.compile(r"^/products(?:/(\d+))?$")
ORDER_ROUTE = re.compile(r"^/orders(?:/(\d+))?$")

SEED = [
    ("A5 notebook", 120.0, 50),
    ("Gel pen set (5)", 90.0, 40),
    ("Desk lamp", 899.0, 15),
    ("USB-C cable 1m", 249.0, 30),
    ("Laptop stand", 1299.0, 10),
    ("Wireless mouse", 649.0, 20),
]


def connect():
    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def create_database():
    with closing(connect()) as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                price REAL NOT NULL CHECK (price >= 0),
                stock INTEGER NOT NULL CHECK (stock >= 0)
            );
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                total REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                product_id INTEGER NOT NULL REFERENCES products(id),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                price REAL NOT NULL
            );
            """
        )
        con.commit()
        if con.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
            con.executemany("INSERT INTO products (name, price, stock) VALUES (?, ?, ?)", SEED)
            con.commit()


def list_products():
    with closing(connect()) as con:
        rows = con.execute("SELECT id, name, price, stock FROM products ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def get_product(product_id):
    with closing(connect()) as con:
        row = con.execute(
            "SELECT id, name, price, stock FROM products WHERE id = ?", (product_id,)
        ).fetchone()
    return dict(row) if row else None


def list_orders():
    with closing(connect()) as con:
        rows = con.execute(
            "SELECT id, created_at, total FROM orders ORDER BY id DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_order(order_id):
    with closing(connect()) as con:
        order = con.execute(
            "SELECT id, created_at, total FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if not order:
            return None
        items = con.execute(
            """SELECT oi.product_id, p.name, oi.quantity, oi.price
               FROM order_items oi JOIN products p ON p.id = oi.product_id
               WHERE oi.order_id = ?""",
            (order_id,),
        ).fetchall()
    result = dict(order)
    result["items"] = [dict(item) for item in items]
    return result


def create_order(payload):
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("items must be a non-empty list")

    wanted = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each item must be an object")
        product_id = item.get("product_id")
        quantity = item.get("quantity")
        if not isinstance(product_id, int) or isinstance(product_id, bool):
            raise ValueError("product_id must be an integer")
        if not isinstance(quantity, int) or isinstance(quantity, bool) or not 1 <= quantity <= 99:
            raise ValueError("quantity must be an integer between 1 and 99")
        wanted[product_id] = wanted.get(product_id, 0) + quantity

    with closing(connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            total = 0.0
            for product_id, quantity in wanted.items():
                row = con.execute(
                    "SELECT price, stock FROM products WHERE id = ?", (product_id,)
                ).fetchone()
                if not row:
                    con.rollback()
                    raise LookupError(f"product {product_id} does not exist")
                if row["stock"] < quantity:
                    con.rollback()
                    raise RuntimeError(f"not enough stock for product {product_id}")
                total += row["price"] * quantity

            cursor = con.execute("INSERT INTO orders (total) VALUES (?)", (round(total, 2),))
            order_id = cursor.lastrowid
            for product_id, quantity in wanted.items():
                price = con.execute(
                    "SELECT price FROM products WHERE id = ?", (product_id,)
                ).fetchone()["price"]
                con.execute(
                    "INSERT INTO order_items (order_id, product_id, quantity, price) VALUES (?, ?, ?, ?)",
                    (order_id, product_id, quantity, price),
                )
                con.execute(
                    "UPDATE products SET stock = stock - ? WHERE id = ?", (quantity, product_id)
                )
            con.commit()
        except Exception:
            con.rollback()
            raise
    return get_order(order_id)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(status)
        if data is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        product_match = PRODUCT_ROUTE.match(path)
        order_match = ORDER_ROUTE.match(path)
        if product_match:
            product_id = product_match.group(1)
            if product_id is None:
                return self._send(200, list_products())
            product = get_product(int(product_id))
            if product is None:
                return self._send(404, {"error": "product not found"})
            return self._send(200, product)
        if order_match:
            order_id = order_match.group(1)
            if order_id is None:
                return self._send(200, list_orders())
            order = get_order(int(order_id))
            if order is None:
                return self._send(404, {"error": "order not found"})
            return self._send(200, order)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if not ORDER_ROUTE.match(path) or ORDER_ROUTE.match(path).group(1) is not None:
            return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            order = create_order(payload)
        except (ValueError, json.JSONDecodeError) as exc:
            return self._send(400, {"error": str(exc)})
        except LookupError as exc:
            return self._send(404, {"error": str(exc)})
        except RuntimeError as exc:
            return self._send(409, {"error": str(exc)})
        self._send(201, order)

    def log_message(self, format, *args):
        print("%s - %s" % (self.address_string(), format % args))


def main():
    create_database()
    server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    print("Mini store API on http://127.0.0.1:8000/products")
    server.serve_forever()


if __name__ == "__main__":
    main()
