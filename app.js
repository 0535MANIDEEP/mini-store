/**
 * Mini store frontend.
 *
 * Talks to api.py (Python + SQLite). The cart lives in localStorage; prices and
 * the order total are always computed by the server, never trusted from here.
 * Login sets an HttpOnly cookie on the API origin; every authenticated request
 * sends it with credentials: 'include'. All text is rendered with textContent,
 * never innerHTML.
 */

// Same host as the page (localhost, not 127.0.0.1): localhost:8782 -> localhost:8000
// is same-site, so the SameSite=Lax session cookie is sent. Different ports still
// mean cross-origin, which is why the API allows this origin with credentials.
const API_BASE = 'http://localhost:8000';
const CART_KEY = 'mini-store-cart';

const productList = document.getElementById('product-list');
const apiWarning = document.getElementById('api-warning');
const cartPanel = document.getElementById('cart-panel');
const cartToggle = document.getElementById('cart-toggle');
const cartClose = document.getElementById('cart-close');
const cartCount = document.getElementById('cart-count');
const cartList = document.getElementById('cart-list');
const cartTotal = document.getElementById('cart-total');
const cartMessage = document.getElementById('cart-message');
const placeOrder = document.getElementById('place-order');
const orderResult = document.getElementById('order-result');
const authForm = document.getElementById('auth-form');
const authUsername = document.getElementById('auth-username');
const authPassword = document.getElementById('auth-password');
const authRegister = document.getElementById('auth-register');
const authSignedIn = document.getElementById('auth-signed-in');
const authWho = document.getElementById('auth-who');
const authLogout = document.getElementById('auth-logout');
const authMessage = document.getElementById('auth-message');

let products = [];
let currentUser = null;

function readCart() {
  try {
    const parsed = JSON.parse(localStorage.getItem(CART_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter((entry) => Number.isInteger(entry)) : [];
  } catch {
    return [];
  }
}

function saveCart(cart) {
  localStorage.setItem(CART_KEY, JSON.stringify(cart));
}

function money(value) {
  return '₹' + Number(value).toFixed(2);
}

async function loadProducts() {
  try {
    const res = await fetch(API_BASE + '/products');
    if (!res.ok) throw new Error('status ' + res.status);
    products = await res.json();
    apiWarning.hidden = true;
  } catch {
    products = [];
    apiWarning.hidden = false;
  }
  renderProducts();
}

function renderProducts() {
  productList.replaceChildren();
  for (const product of products) {
    const li = document.createElement('li');
    li.className = 'product-card';

    const h2 = document.createElement('h2');
    h2.textContent = product.name;
    const price = document.createElement('p');
    price.className = 'product-price';
    price.textContent = money(product.price);
    const stock = document.createElement('p');
    stock.className = 'product-stock';
    stock.textContent = product.stock > 0 ? product.stock + ' in stock' : 'Out of stock';

    const add = document.createElement('button');
    add.type = 'button';
    add.textContent = 'Add to cart';
    add.disabled = product.stock <= 0;
    add.addEventListener('click', () => addToCart(product.id));

    li.append(h2, price, stock, add);
    productList.appendChild(li);
  }
}

function addToCart(productId) {
  const cart = readCart();
  cart.push(productId);
  saveCart(cart);
  renderCart();
  cartPanel.hidden = false;
  cartToggle.setAttribute('aria-expanded', 'true');
}

function removeFromCart(index) {
  const cart = readCart();
  cart.splice(index, 1);
  saveCart(cart);
  renderCart();
}

function cartLines() {
  const cart = readCart();
  const counts = new Map();
  cart.forEach((id) => counts.set(id, (counts.get(id) || 0) + 1));
  return [...counts.entries()].map(([id, quantity]) => {
    const product = products.find((p) => p.id === id);
    return { id, quantity, product };
  });
}

function renderCart() {
  const cart = readCart();
  cartCount.textContent = String(cart.length);
  cartList.replaceChildren();
  let total = 0;

  for (const line of cartLines()) {
    const li = document.createElement('li');
    li.className = 'cart-item';
    const name = line.product ? line.product.name : 'Product ' + line.id;
    const price = line.product ? line.product.price * line.quantity : 0;
    total += price;

    const label = document.createElement('span');
    label.textContent = name + ' x' + line.quantity + ' (' + money(price) + ')';

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'Remove';
    remove.setAttribute('aria-label', 'Remove one ' + name);
    const index = cart.indexOf(line.id);
    remove.addEventListener('click', () => removeFromCart(index));

    li.append(label, remove);
    cartList.appendChild(li);
  }

  cartTotal.textContent = money(total);
  placeOrder.disabled = cart.length === 0;
}

async function sendAuth(path, body) {
  try {
    const res = await fetch(API_BASE + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => null);
    return { ok: res.ok, status: res.status, data };
  } catch {
    return { ok: false, status: 0, data: null };
  }
}

async function refreshAuth() {
  try {
    const res = await fetch(API_BASE + '/me', { credentials: 'include' });
    currentUser = res.ok ? await res.json() : null;
  } catch {
    currentUser = null;
  }
  renderAuth();
}

function renderAuth() {
  const signedIn = Boolean(currentUser);
  authForm.hidden = signedIn;
  authSignedIn.hidden = !signedIn;
  if (signedIn) {
    authWho.textContent = 'Signed in as ' + currentUser.username + ' (' + currentUser.role + ')';
  }
}

async function submitAuth(createFirst) {
  const username = authUsername.value.trim();
  const password = authPassword.value;
  authMessage.textContent = '';
  if (createFirst) {
    const created = await sendAuth('/register', { username, password });
    if (!created.ok) {
      authMessage.textContent = created.data ? created.data.error : 'Could not reach the API.';
      return;
    }
  }
  const result = await sendAuth('/login', { username, password });
  if (!result.ok) {
    authMessage.textContent = result.data ? result.data.error : 'Could not reach the API.';
    return;
  }
  authPassword.value = '';
  await refreshAuth();
}

authForm.addEventListener('submit', (event) => {
  event.preventDefault();
  submitAuth(false);
});
authRegister.addEventListener('click', () => submitAuth(true));
authLogout.addEventListener('click', async () => {
  await sendAuth('/logout', {});
  await refreshAuth();
});

async function submitOrder() {
  const cart = readCart();
  if (!cart.length) return;
  const counts = new Map();
  cart.forEach((id) => counts.set(id, (counts.get(id) || 0) + 1));
  const items = [...counts.entries()].map(([productId, quantity]) => ({
    product_id: productId,
    quantity,
  }));

  cartMessage.textContent = 'Placing order...';
  try {
    const res = await fetch(API_BASE + '/orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ items }),
    });
    const data = await res.json();
    if (res.status === 401) {
      cartMessage.textContent = 'Log in to place an order.';
      return;
    }
    if (!res.ok) {
      cartMessage.textContent = data.error || 'Order failed.';
      return;
    }
    saveCart([]);
    renderCart();
    cartMessage.textContent = '';
    cartPanel.hidden = true;
    cartToggle.setAttribute('aria-expanded', 'false');
    orderResult.hidden = false;
    orderResult.textContent =
      'Order #' + data.id + ' placed. Server total: ' + money(data.total) + '.';
    await loadProducts();
  } catch {
    cartMessage.textContent = 'Could not reach the API.';
  }
}

cartToggle.addEventListener('click', () => {
  const open = cartPanel.hidden;
  cartPanel.hidden = !open;
  cartToggle.setAttribute('aria-expanded', String(open));
});
cartClose.addEventListener('click', () => {
  cartPanel.hidden = true;
  cartToggle.setAttribute('aria-expanded', 'false');
});
placeOrder.addEventListener('click', submitOrder);

loadProducts();
renderCart();
refreshAuth();
