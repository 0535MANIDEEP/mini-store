"""Tests for api.py against a real HTTP server and a temporary database.

Run: python -m unittest test_api -v
"""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

import api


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

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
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
            "POST", "/orders", {"items": [{"product_id": 1, "quantity": 2}]}
        )
        self.assertEqual(status, 201)
        self.assertEqual(order["total"], round(product["price"] * 2, 2))
        self.assertEqual(len(order["items"]), 1)
        self.assertEqual(order["items"][0]["quantity"], 2)

    def test_04_stock_is_decremented(self):
        _, before = self.request("GET", "/products/1")
        self.request("POST", "/orders", {"items": [{"product_id": 1, "quantity": 3}]})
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
            status, _ = self.request("POST", "/orders", body)
            self.assertEqual(status, 400, f"expected 400 for {body}")

    def test_06_missing_product_and_stock_conflict(self):
        status, _ = self.request("POST", "/orders", {"items": [{"product_id": 9999, "quantity": 1}]})
        self.assertEqual(status, 404)
        _, product = self.request("GET", "/products/1")
        status, _ = self.request(
            "POST", "/orders", {"items": [{"product_id": 1, "quantity": product["stock"] + 1}]}
        )
        self.assertEqual(status, 409)

    def test_07_order_persists_and_lists(self):
        _, orders = self.request("GET", "/orders")
        self.assertGreaterEqual(len(orders), 2)
        order_id = orders[0]["id"]
        status, order = self.request("GET", f"/orders/{order_id}")
        self.assertEqual(status, 200)
        self.assertIn("items", order)
        self.assertEqual(self.request("GET", "/orders/9999")[0], 404)


if __name__ == "__main__":
    unittest.main()
