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
- Accounts: register and log in; passwords are stored as pbkdf2_sha256 with a
  per-user salt, sessions as random tokens in an HttpOnly cookie
- Orders belong to the account that placed them: customers see only their own,
  an admin sees every order with the username
- Honest failure states: the page says when the API is unreachable, and placing
  an order while logged out asks you to log in first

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
| POST | /register | {"username", "password"} | 201, or 409 if the name is taken |
| POST | /login | {"username", "password"} | 200 + session cookie, or 401 |
| POST | /logout | - | 204, clears the cookie |
| GET | /me | - | the current user, or 401 |
| GET | /orders | - | own orders (admin: all, with usernames); login required |
| GET | /orders/<id> | - | one order with items, or 404; someone else's is 404 |
| POST | /orders | {"items": [{"product_id": 1, "quantity": 2}]} | 201 with the order; login required |

Status codes: 400 invalid input, 401 login required or bad credentials,
404 unknown product/order, 409 username taken or not enough stock.
Prices and totals always come from the database, never from the client.

## Tests

```bash
python -m unittest test_api -v
```

Eleven tests against a real HTTP server and a temporary database: seeded
catalog, total computed from the DB, stock decremented, validation errors,
missing product, stock conflict, order persistence, register/login/me,
orders rejected without a cookie, customers seeing only their own orders,
and an admin seeing every order with usernames.

## Files

| File | Purpose |
| --- | --- |
| `api.py` | HTTP API, SQLite schema, seed data, order transaction |
| `test_api.py` | unittest suite over the real server |
| `index.html` | Storefront markup |
| `style.css` | Layout, responsive grid, focus states |
| `app.js` | Fetch products, cart in localStorage, place order |

## Accounts and security

- **Passwords:** `hashlib.pbkdf2_hmac` (SHA-256, 100,000 iterations) with a fresh
  16-byte random salt per user, stored as `algo$iterations$salt$hash`. Never
  plaintext, never a bare hash - a stolen database cannot be cracked with a
  rainbow table. Verification uses `hmac.compare_digest`, which takes constant
  time so the hash cannot be compared byte by byte.
- **Sessions:** `secrets.token_hex(32)` stored server-side with a 24-hour expiry,
  sent as `HttpOnly; SameSite=Lax`. HttpOnly stops JavaScript from reading the
  cookie, so an XSS bug cannot steal the session.
- **One failure message:** unknown username and wrong password both return
  `401 invalid username or password`, so the login form cannot be used to
  discover which usernames exist.
- **CORS:** the storefront origin is echoed with
  `Access-Control-Allow-Credentials: true` - never `*`, because browsers reject
  `*` together with credentials.
- **Order visibility:** another customer's order id returns 404, not 403, so ids
  cannot be probed.
- **Admin:** there is no public admin signup. Promote a account manually:
  `UPDATE users SET role = 'admin' WHERE username = '...';`

## Limits

- No login, no payments, no admin panel. It demonstrates the data flow, not a
  production shop.
- The frontend expects the API on 127.0.0.1:8000 (local demo).
- Single SQLite file; no concurrency beyond what SQLite provides.

## Author

Manideep Daram
Portfolio: https://0535manideep.github.io/manideepdaram/
GitHub: https://github.com/0535MANIDEEP
