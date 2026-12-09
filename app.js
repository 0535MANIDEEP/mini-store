/**
 * Mini store frontend.
 *
 * Talks to api.py (Python + SQLite). The cart lives in localStorage; prices and
 * the order total are always computed by the server, never trusted from here.
 * All product text is rendered with textContent, never innerHTML.
 */

const API_BASE = 'http://127.0.0.1:8000';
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

let products = [];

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
      body: JSON.stringify({ items }),
    });
    const data = await res.json();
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
