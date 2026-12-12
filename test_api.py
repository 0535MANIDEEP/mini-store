"""Tests for api.py against a real HTTP server and a temporary database.

Run: python -m unittest test_api -v
"""

import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

import api

PASSWORD = "correct-horse-9"


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        api.DATABASE = str(Path(cls.tmp.name) / "test.db")
        api.create_database()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.shopper = cls.register_and_login("shopper")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    @classmethod
    def register_and_login(cls, username):
        """Register a user and return their session token from the Set-Cookie header."""
        body = json.dumps({"username": username, "password": PASSWORD}).encode()
        req = urllib.request.Request(cls.base + "/register", data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            urllib.request.urlopen(req)
        except urllib.error.HTTPError as err:
            if err.code != 409:  # already registered by an earlier test
                raise
        req = urllib.request.Request(cls.base + "/login", data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req) as res:
            cookie = res.headers.get("Set-Cookie", "")
        return cookie.split("session=")[1].split(";")[0]

    def request(self, method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Cookie", f"session={token}")
        try:
            with urllib.request.urlopen(req) as res:
                raw = res.read()
                return res.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read()
            return err.code, json.loads(raw) if raw else None

    def test_01_products_are_seeded(self):
        status, products = self.request("GET", "/products")
        self.assertEqual(status, 200)
        self.assertEqual(len(products), len(api.SEED))
        first = products[0]
        for key in ("id", "name", "price", "stock"):
            self.assertIn(key, first)

    def test_02_single_product_and_404(self):
        status, product = self.request("GET", "/products/1")
        self.assertEqual(status, 200)
        self.assertEqual(product["name"], api.SEED[0][0])
        self.assertEqual(self.request("GET", "/products/9999")[0], 404)

    def test_03_create_order_computes_total_from_db(self):
        _, product = self.request("GET", "/products/1")
        status, order = self.request(
            "POST", "/orders", {"items": [{"product_id": 1, "quantity": 2}]},
            token=self.shopper,
        )
        self.assertEqual(status, 201)
        self.assertEqual(order["total"], round(product["price"] * 2, 2))
        self.assertEqual(len(order["items"]), 1)
        self.assertEqual(order["items"][0]["quantity"], 2)

    def test_04_stock_is_decremented(self):
        _, before = self.request("GET", "/products/1")
        self.request(
            "POST", "/orders", {"items": [{"product_id": 1, "quantity": 3}]},
            token=self.shopper,
        )
        _, after = self.request("GET", "/products/1")
        self.assertEqual(after["stock"], before["stock"] - 3)

    def test_05_validation_errors(self):
        for body in (
            {},
            {"items": []},
            {"items": [{"product_id": "1", "quantity": 1}]},
            {"items": [{"product_id": 1, "quantity": 0}]},
            {"items": [{"product_id": 1, "quantity": 101}]},
            {"items": [{"product_id": 1, "quantity": True}]},
        ):
            status, _ = self.request("POST", "/orders", body, token=self.shopper)
            self.assertEqual(status, 400, f"expected 400 for {body}")

    def test_06_missing_product_and_stock_conflict(self):
        status, _ = self.request(
            "POST", "/orders", {"items": [{"product_id": 9999, "quantity": 1}]},
            token=self.shopper,
        )
        self.assertEqual(status, 404)
        _, product = self.request("GET", "/products/1")
        status, _ = self.request(
            "POST", "/orders", {"items": [{"product_id": 1, "quantity": product["stock"] + 1}]},
            token=self.shopper,
        )
        self.assertEqual(status, 409)

    def test_07_order_persists_and_lists(self):
        _, orders = self.request("GET", "/orders", token=self.shopper)
        self.assertGreaterEqual(len(orders), 2)
        order_id = orders[0]["id"]
        status, order = self.request("GET", f"/orders/{order_id}", token=self.shopper)
        self.assertEqual(status, 200)
        self.assertIn("items", order)
        self.assertEqual(self.request("GET", "/orders/9999", token=self.shopper)[0], 404)

    def test_08_register_login_and_me(self):
        status, body = self.request(
            "POST", "/register", {"username": "new-user_1", "password": PASSWORD}
        )
        self.assertEqual(status, 201)
        self.assertEqual(body["role"], "customer")
        # duplicate username -> 409
        status, _ = self.request(
            "POST", "/register", {"username": "new-user_1", "password": PASSWORD}
        )
        self.assertEqual(status, 409)
        # weak password and short username -> 400
        status, _ = self.request(
            "POST", "/register", {"username": "ok-name", "password": "short"}
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "POST", "/register", {"username": "x", "password": PASSWORD}
        )
        self.assertEqual(status, 400)
        # wrong password -> 401 with the same message as an unknown user
        status, wrong = self.request(
            "POST", "/login", {"username": "new-user_1", "password": "wrong-pass-1"}
        )
        self.assertEqual(status, 401)
        status, unknown = self.request(
            "POST", "/login", {"username": "nobody-here", "password": PASSWORD}
        )
        self.assertEqual(status, 401)
        self.assertEqual(wrong, unknown)
        # good login -> 200 and /me works with the cookie
        token = self.register_and_login("new-user_1")
        status, me = self.request("GET", "/me", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(me["username"], "new-user_1")
        self.assertEqual(self.request("GET", "/me")[0], 401)

    def test_09_orders_require_login(self):
        status, body = self.request(
            "POST", "/orders", {"items": [{"product_id": 1, "quantity": 1}]}
        )
        self.assertEqual(status, 401)
        self.assertEqual(body["error"], "login required")
        self.assertEqual(self.request("GET", "/orders")[0], 401)
        self.assertEqual(self.request("GET", "/orders/1")[0], 401)

    def test_10_customers_see_only_their_own_orders(self):
        alice = self.register_and_login("alice")
        bob = self.register_and_login("bob")
        status, _ = self.request(
            "POST", "/orders", {"items": [{"product_id": 2, "quantity": 1}]}, token=alice
        )
        self.assertEqual(status, 201)
        status, _ = self.request(
            "POST", "/orders", {"items": [{"product_id": 3, "quantity": 1}]}, token=bob
        )
        self.assertEqual(status, 201)
        _, alice_orders = self.request("GET", "/orders", token=alice)
        _, bob_orders = self.request("GET", "/orders", token=bob)
        self.assertTrue(alice_orders)
        self.assertTrue(bob_orders)
        alice_ids = {order["id"] for order in alice_orders}
        bob_ids = {order["id"] for order in bob_orders}
        self.assertFalse(alice_ids & bob_ids)
        # alice cannot open bob's order: reported as 404, not 403
        status, _ = self.request("GET", f"/orders/{max(bob_ids)}", token=alice)
        self.assertEqual(status, 404)

    def test_11_admin_sees_every_order_with_username(self):
        carol = self.register_and_login("carol")
        self.request(
            "POST", "/orders", {"items": [{"product_id": 4, "quantity": 1}]}, token=carol
        )
        # promote carol directly in the database: the API has no admin signup
        with closing(sqlite3.connect(api.DATABASE)) as con:
            con.execute("UPDATE users SET role = 'admin' WHERE username = 'carol'")
            con.commit()
        admin = self.register_and_login("carol")
        _, orders = self.request("GET", "/orders", token=admin)
        usernames = {order.get("username") for order in orders}
        self.assertIn("carol", usernames)
        self.assertIn("shopper", usernames)
        # logout invalidates the session
        self.request("POST", "/logout", {}, token=admin)
        self.assertEqual(self.request("GET", "/orders", token=admin)[0], 401)


if __name__ == "__main__":
    unittest.main()
