"use strict";

const initial = { physical: 10, quota: 0, cut: false, sales: [] };
const storageKey = "comercial-andina-pages-v1";
let state = structuredClone(initial);
try {
  const saved = localStorage.getItem(storageKey);
  if (saved) state = JSON.parse(saved);
} catch {
  // The demo still works when browser storage is unavailable.
}

const content = document.querySelector("#content");
const status = document.querySelector("#status");
const titles = { resumen: "Panel general", inventario: "Inventario", caja: "Caja y sincronización" };

function node(tag, label, className) {
  const element = document.createElement(tag);
  if (label !== undefined) element.textContent = label;
  if (className) element.className = className;
  return element;
}

function card(title) {
  const section = node("section", undefined, "card");
  section.append(node("h2", title));
  return section;
}

function action(text, run, secondary = false) {
  const button = node("button", text, secondary ? "secondary" : "");
  button.type = "button";
  button.onclick = run;
  return button;
}

function update(message) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(state));
  } catch {
    // Keep the current session usable without persistence.
  }
  render(message);
}

function grid(title, columns, rows, empty) {
  const section = card(title);
  if (!rows.length) {
    section.append(node("p", empty, "empty"));
    return section;
  }
  const container = node("div", undefined, "table");
  const table = node("table");
  const head = table.createTHead().insertRow();
  for (const label of columns) {
    const cell = node("th", label);
    cell.scope = "col";
    head.append(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const current = body.insertRow();
    row.forEach(value => current.append(node("td", value)));
  }
  container.append(table);
  section.append(container);
  return section;
}

function pending() {
  return state.sales.filter(sale => !sale.synced);
}

function synchronize() {
  for (const sale of pending()) {
    state.physical -= sale.units;
    sale.synced = true;
  }
}

function availability() {
  return state.physical - state.quota - pending().reduce((total, sale) => total + sale.units, 0);
}

function inventory() {
  const reserved = state.quota + pending().reduce((sum, sale) => sum + sale.units, 0);
  return grid("Existencias por ubicación",
    ["SKU", "Producto", "Ubicación", "Stock físico central", "Apartado para caja", "Disponible en web"], [
      ["AND-008", "Lote offline", "Sucursal Norte", state.physical, reserved, availability()],
      ["AND-001", "Arroz 1 kg", "Bodega central", 25, 0, 25],
      ["AND-002", "Aceite 1 L", "Sucursal Centro", 16, 0, 16],
      ["AND-006", "Fideos 400 g", "Sucursal Sur", 2, 0, 2],
    ]);
}

function caja() {
  const section = card("Simular el corte de Sucursal Norte");
  section.append(node("p", "Aparta las 10 unidades para caja, activa el corte y registra una venta. Al reconectar, comprueba la salida en el inventario.", "step"));
  const controls = node("div", undefined, "demo-actions");
  const allocate = action("Apartar 10 unidades", () => {
    state.quota = 10;
    update("Las 10 unidades quedaron apartadas. La disponibilidad web bajó a 0.");
  });
  allocate.disabled = state.cut || state.quota > 0 || state.physical !== 10 || state.sales.length > 0;
  const connection = action(state.cut ? "Reconectar y sincronizar" : "Simular corte", () => {
    state.cut = !state.cut;
    if (!state.cut) synchronize();
    update(state.cut ? "Corte simulado. La caja sigue operativa." : "Conexión restablecida. Cola sincronizada.");
  }, true);
  controls.append(allocate, connection, action("Reiniciar demo", () => {
    state = structuredClone(initial);
    update("Demo reiniciada.");
  }, true));
  section.append(controls, node("p", `Conexión: ${state.cut ? "Sin conexión" : "En línea"} · Cupo local: ${state.quota} · Pendientes: ${pending().length}`));
  const form = node("form");
  const label = node("label", "Unidades de Lote offline");
  const input = node("input");
  input.type = "number";
  input.min = "1";
  input.max = "10";
  input.value = String(state.quota || 1);
  input.required = true;
  label.append(input);
  form.append(label, node("button", "Confirmar venta"));
  form.onsubmit = event => {
    event.preventDefault();
    const units = Number(input.value);
    if (!Number.isInteger(units) || units < 1 || units > state.quota) {
      status.textContent = "Cupo local insuficiente. Aparta las unidades antes de vender.";
      status.classList.add("error");
      return;
    }
    const code = "CA-" + crypto.randomUUID().slice(0, 8).toUpperCase();
    state.quota -= units;
    state.sales.push({ code, units, synced: false });
    if (!state.cut) synchronize();
    update("Venta confirmada. Comprobante " + code);
  };
  section.append(form);
  return section;
}

function render(message = "") {
  const key = location.hash.slice(1);
  const page = Object.hasOwn(titles, key) ? key : "resumen";
  document.querySelector("#title").textContent = titles[page];
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === "#" + page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  status.textContent = message;
  status.classList.remove("error");
  content.replaceChildren();
  if (page === "resumen") {
    const metrics = node("div", undefined, "metrics");
    for (const [label, value] of [
      ["Ubicaciones", 4], ["Ventas en la demo", state.sales.length],
      ["Lote disponible en web", availability()], ["Ventas pendientes", pending().length],
    ]) {
      const metric = node("div", label, "card metric");
      metric.append(node("strong", value));
      metrics.append(metric);
    }
    const tour = card("Prueba una venta sin conexión");
    tour.append(node("p", "La caja utiliza un cupo reservado para evitar que las mismas unidades se vendan en la tienda virtual."));
    tour.append(action("Abrir simulación de caja", () => { location.hash = "caja"; }));
    content.append(metrics, tour);
  }
  if (page === "resumen" || page === "inventario") content.append(inventory());
  if (page === "caja") content.append(caja(), grid("Comprobantes", ["Código", "Unidades", "Estado"],
    [...state.sales].reverse().map(sale => [sale.code, sale.units, sale.synced ? "Sincronizada" : "Pendiente"]),
    "Aparta stock y confirma una venta para generar el primer comprobante."));
}

window.addEventListener("hashchange", () => render());
render();
