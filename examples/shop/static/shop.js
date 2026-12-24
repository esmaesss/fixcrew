const cart = new Map();

function addToCart(id) {
  cart.set(id, (cart.get(id) || 0) + 1);
}

/** Sends the cart to the server and empties it if the order was accepted. */
async function checkout() {
  const items = [...cart].map(([id, quantity]) => ({ id, quantity }));
  const response = await fetch("/api/orders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items }),
  });
  if (response.ok) cart.clear();
  else alert("The order could not be placed");
}

async function cancelOrder(id) {
  if (!confirm("Cancel this order?")) return;
  await fetch(`/api/orders/${id}`, { method: "DELETE" });
  location.reload();
}

const filterProducts = (text) => {
  for (const item of document.querySelectorAll(".product")) {
    item.hidden = !item.textContent.toLowerCase().includes(text.toLowerCase());
  }
};
