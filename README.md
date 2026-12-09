# Mini Store

A small, working e-commerce demo: product catalog, cart and orders backed by a
Python REST API and SQLite, with a vanilla JavaScript storefront.

Python standard library only for the backend (http.server + sqlite3), no build
step for the frontend.

## What works

- Product catalog loaded from the API (name, price, stock)
- Cart persisted in localStorage
- Placing an order: the server validates the cart, recomputes the total from the
  database prices, checks stock, decrements it and stores the order
- Order confirmation with the server total, and the catalog refreshes
- Honest failure states: the page says when the API is unreachable

## Run it

Two terminals in this folder:

```bash
python api.py            # API on http://127.0.0.1:8000
python -m http.server 8782   # storefront on http://localhost:8782
```

Open http://localhost:8782/

## API

| Method | Path | Body | Returns |
| --- | --- | --- | --- |
| GET | /products | - | all products |
| GET | /products/<id> | - | one product, or 404 |
| GET | /orders | - | all orders |
| GET | /orders/<id> | - | one order with items, or 404 |
| POST | /orders | {"items": [{"product_id": 1, "quantity": 2}]} | 201 with the order |

Status codes: 400 invalid input, 404 unknown product/order, 409 not enough stock.
Prices and totals always come from the database, never from the client.

## Tests

```bash
python -m unittest test_api -v
```

Seven tests against a real HTTP server and a temporary database: seeded
catalog, total computed from the DB, stock decremented, validation errors,
missing product, stock conflict, and order persistence.

## Files

| File | Purpose |
| --- | --- |
| `api.py` | HTTP API, SQLite schema, seed data, order transaction |
| `test_api.py` | unittest suite over the real server |
| `index.html` | Storefront markup |
| `style.css` | Layout, responsive grid, focus states |
| `app.js` | Fetch products, cart in localStorage, place order |

## Limits

- No login, no payments, no admin panel. It demonstrates the data flow, not a
  production shop.
- The frontend expects the API on 127.0.0.1:8000 (local demo).
- Single SQLite file; no concurrency beyond what SQLite provides.

## Author

Manideep Daram
Portfolio: https://0535manideep.github.io/manideepdaram/
GitHub: https://github.com/0535MANIDEEP
