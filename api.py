"""Mini store API: products, orders, accounts, SQLite storage.

Python standard library only. Run: python api.py (http://127.0.0.1:8000)

Endpoints:
  GET  /products          list products
  GET  /products/<id>     one product
  POST /register          {"username", "password"} -> 201 (409 if taken)
  POST /login             {"username", "password"} -> 200 + session cookie
  POST /logout            -> 204, clears the session cookie
  GET  /me                current user, or 401
  GET  /orders            own orders (admin sees all), requires login
  GET  /orders/<id>       one order with its items, requires login
  POST /orders            {"items": [{"product_id": 1, "quantity": 2}]}, requires login

Prices are always read from the database, never from the client.
Stock is checked and decremented inside one transaction.
Passwords are stored as pbkdf2_sha256 with a per-user salt; the login sets a
random session token in an HttpOnly cookie.
"""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATABASE = "store.db"
PRODUCT_ROUTE = re.compile(r"^/products(?:/(\d+))?$")
ORDER_ROUTE = re.compile(r"^/orders(?:/(\d+))?$")
SESSION_TTL_SECONDS = 24 * 60 * 60
PBKDF2_ITERATIONS = 100_000
MIN_PASSWORD_LENGTH = 8
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
# Credentialed CORS: the storefront origin, never "*", because browsers reject
# Access-Control-Allow-Origin: * together with credentials.
STOREFRONT_ORIGIN = "http://localhost:8782"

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
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer', 'admin')),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at REAL NOT NULL
            );
            """
        )
        # Databases created before accounts existed gain a user_id column.
        order_columns = [row[1] for row in con.execute("PRAGMA table_info(orders)")]
        if "user_id" not in order_columns:
            con.execute("ALTER TABLE orders ADD COLUMN user_id INTEGER REFERENCES users(id)")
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


def list_orders(user):
    with closing(connect()) as con:
        if user["role"] == "admin":
            rows = con.execute(
                """SELECT o.id, o.created_at, o.total, u.username
                   FROM orders o LEFT JOIN users u ON u.id = o.user_id
                   ORDER BY o.id DESC"""
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT id, created_at, total FROM orders WHERE user_id = ? ORDER BY id DESC",
                (user["id"],),
            ).fetchall()
    return [dict(row) for row in rows]


def get_order(order_id, user):
    with closing(connect()) as con:
        order = con.execute(
            "SELECT id, created_at, total, user_id FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if not order:
            return None
        # Another customer's order is reported as missing, not as forbidden,
        # so the id cannot be probed.
        if user["role"] != "admin" and order["user_id"] != user["id"]:
            return None
        items = con.execute(
            """SELECT oi.product_id, p.name, oi.quantity, oi.price
               FROM order_items oi JOIN products p ON p.id = oi.product_id
               WHERE oi.order_id = ?""",
            (order_id,),
        ).fetchall()
    return {
        "id": order["id"],
        "created_at": order["created_at"],
        "total": order["total"],
        "items": [dict(item) for item in items],
    }


def create_order(payload, user_id):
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

            cursor = con.execute(
                "INSERT INTO orders (total, user_id) VALUES (?, ?)",
                (round(total, 2), user_id),
            )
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
    return get_order(order_id, {"id": user_id, "role": "customer"})


def hash_password(password):
    """pbkdf2_sha256 with a per-user salt, stored as algo$iterations$salt$hash."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, iterations, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)
        )
        # Constant-time compare: a normal == can leak the hash byte by byte.
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def register_user(username, password):
    if not isinstance(username, str) or not USERNAME_RE.match(username):
        raise ValueError("username must be 3-30 letters, digits, dot, dash or underscore")
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    with closing(connect()) as con:
        try:
            con.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, hash_password(password)),
            )
            con.commit()
        except sqlite3.IntegrityError:
            raise RuntimeError("username is already taken")
    return {"username": username, "role": "customer"}


def login_user(username, password):
    with closing(connect()) as con:
        row = con.execute(
            "SELECT id, username, role, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        # One message for every failure, so the username list cannot be probed.
        if not row or not verify_password(password or "", row["password_hash"]):
            raise PermissionError("invalid username or password")
        token = secrets.token_hex(32)
        con.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        con.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
            (token, row["id"], time.time() + SESSION_TTL_SECONDS),
        )
        con.commit()
        user = {"id": row["id"], "username": row["username"], "role": row["role"]}
    return token, user


def user_from_token(token):
    if not token:
        return None
    with closing(connect()) as con:
        row = con.execute(
            """SELECT u.id, u.username, u.role FROM sessions s
               JOIN users u ON u.id = s.user_id
               WHERE s.token = ? AND s.expires_at > ?""",
            (token, time.time()),
        ).fetchone()
    return dict(row) if row else None


def logout_user(token):
    if not token:
        return
    with closing(connect()) as con:
        con.execute("DELETE FROM sessions WHERE token = ?", (token,))
        con.commit()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, data=None, cookie=None):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(status)
        if data is not None:
            self.send_header("Content-Type", "application/json")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        origin = self.headers.get("Origin")
        if origin == STOREFRONT_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        origin = self.headers.get("Origin")
        if origin == STOREFRONT_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _session_token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get("session")
        return morsel.value if morsel else None

    def _current_user(self):
        return user_from_token(self._session_token())

    @staticmethod
    def _session_cookie(token):
        return f"session={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_TTL_SECONDS}"

    def do_GET(self):
        path = self.path.split("?")[0]
        product_match = PRODUCT_ROUTE.match(path)
        order_match = ORDER_ROUTE.match(path)
        if path == "/me":
            user = self._current_user()
            if user is None:
                return self._send(401, {"error": "login required"})
            return self._send(200, user)
        if product_match:
            product_id = product_match.group(1)
            if product_id is None:
                return self._send(200, list_products())
            product = get_product(int(product_id))
            if product is None:
                return self._send(404, {"error": "product not found"})
            return self._send(200, product)
        if order_match:
            user = self._current_user()
            if user is None:
                return self._send(401, {"error": "login required"})
            order_id = order_match.group(1)
            if order_id is None:
                return self._send(200, list_orders(user))
            order = get_order(int(order_id), user)
            if order is None:
                return self._send(404, {"error": "order not found"})
            return self._send(200, order)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            return self._send(400, {"error": str(exc)})

        if path == "/register":
            try:
                user = register_user(payload.get("username"), payload.get("password"))
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            except RuntimeError as exc:
                return self._send(409, {"error": str(exc)})
            return self._send(201, user)

        if path == "/login":
            try:
                token, user = login_user(payload.get("username"), payload.get("password"))
            except PermissionError as exc:
                return self._send(401, {"error": str(exc)})
            return self._send(200, user, cookie=self._session_cookie(token))

        if path == "/logout":
            logout_user(self._session_token())
            return self._send(204, cookie="session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")

        if not ORDER_ROUTE.match(path) or ORDER_ROUTE.match(path).group(1) is not None:
            return self._send(404, {"error": "not found"})
        user = self._current_user()
        if user is None:
            return self._send(401, {"error": "login required"})
        try:
            order = create_order(payload, user["id"])
        except ValueError as exc:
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
