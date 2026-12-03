const branch = Number(document.body.dataset.branch);
const nav = document.querySelector("#nav");
const title = document.querySelector("#title");
const content = document.querySelector("#content");
const status = document.querySelector("#status");
const roles = { admin: "Administrador", gerente: "Gerente", oper: "Secretaria de operaciones" };
const money = new Intl.NumberFormat("es-EC", { style: "currency", currency: "USD" });
let user = null;
let renderVersion = 0;
let refreshBranch = null;

function el(type, text, className) {
  const node = document.createElement(type);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function api(path, data) {
  const response = await fetch("/api/" + path, data === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data)
  });
  const body = await response.json();
  if (!response.ok) {
    const error=new Error(typeof body.detail==="string"?body.detail:"Revisa los campos requeridos.");
    error.fields=Array.isArray(body.detail)?body.detail.map(issue=>issue.loc[1]):[];
    throw error;
  }
  return body;
}

function message(text = "", error = false) {
  status.textContent = text;
  status.classList.toggle("error", error);
}

function card(name) {
  const section = el("section", undefined, "card");
  section.append(el("h2", name));
  return section;
}

function button(label, fn) {
  const btn = el("button", label);
  btn.type = "button";
  btn.onclick = async () => {
    btn.disabled = true;
    try { await fn(); } catch (error) { message(error.message, true); }
    finally { btn.disabled = false; }
  };
  return btn;
}

function grid(name, rows, manage) {
  const section = card(name);
  if (!rows.length) {
    section.append(el("p", "Todavía no hay registros.", "empty"));
    return section;
  }
  const area = el("div", undefined, "table");
  const table = el("table");
  const columns = Object.keys(rows[0]);
  const header = table.createTHead().insertRow();
  for (const column of columns) {
    const th = el("th", column.replaceAll("_", " "));
    th.scope = "col";
    header.append(th);
  }
  if (manage) header.append(el("th", "Acciones"));
  const tbody = table.createTBody();
  for (const row of rows) {
    const tr = tbody.insertRow();
    for (const col of columns) {
      const value = col.endsWith("_centavos") ? money.format(row[col] / 100) : row[col];
      tr.append(el("td", value ?? "—"));
    }
    if (manage) tr.insertCell().append(...manage(row));
  }
  area.append(table);
  section.append(area);
  return section;
}

function field(form, name, label, choices, type = "text", options = {}) {
  const wrapper = el("label", label);
  const control = el(choices ? "select" : "input");
  control.name = name;
  control.required = !options.optional;
  if (choices) {
    if (!options.fixed) control.append(new Option(options.placeholder || "Selecciona", ""));
    for (const row of choices) control.append(new Option(row.name, row.id));
  } else {
    control.type = type;
    control.maxLength = 250;
    if (type === "email") control.autocomplete = "email";
    if (type === "number") {
      control.step = "1";
      if (options.min !== undefined) control.min = options.min;
    }
  }
  if (options.value !== undefined) control.value = options.value;
  wrapper.append(control);
  form.append(wrapper);
  return control;
}

function formCard(name, label, submit) {
  const section = card(name);
  const form = el("form");
  const save = el("button", label);
  form.onsubmit = async (event) => {
    event.preventDefault();
    save.disabled = true;
    message();
    for (const control of form.querySelectorAll("[aria-invalid]")) {
      control.removeAttribute("aria-invalid");
      control.parentElement.querySelector(".field-error")?.remove();
    }
    try { await submit(form); } catch (error) {
      message(error.message,true);
      for (const key of new Set(error.fields||[])) {
        const control=form.elements.namedItem(key);
        if (!control?.parentElement) continue;
        control.setAttribute("aria-invalid","true");
        control.parentElement.append(el("small","Revisa este valor.","field-error"));
      }
    } finally { save.disabled = false; }
  };
  section.append(form);
  return { section, form, save, finish() { form.append(save); return section; } };
}

function values(form, numbers = []) {
  const data = Object.fromEntries(new FormData(form));
  for (const key of numbers) {
    if (data[key] !== undefined) data[key] = data[key] === "" ? null : Number(data[key]);
  }
  return data;
}

function actionForm(name, operation, fields, fixed = {}, editRows, editMap) {
  const item = formCard(name, "Guardar", async form => {
    if (["ajuste","entrada","salida","cancelar","cancelar-compra","transferir"].includes(operation) &&
      !window.confirm("¿Confirmas esta operación?")) return;
    const numericFields = fields.filter(f => f[3] === "number" || (Array.isArray(f[2]) && f[0]!=="role")).map(f => f[0]);
    if (editRows) numericFields.push("id");
    const normalized = values(form,numericFields);
    if (normalized.role !== undefined) normalized.role = form.elements.role.value;
    await api("action/" + operation, { ...normalized, ...fixed });
    clear();
    await render("Operación guardada.");
  });
  for (const info of fields) field(item.form, ...info);
  if (editRows) {
    const picker = field(item.form, "id", "Editar registro", editRows, "number", { optional: true, placeholder: "Nuevo registro" });
    picker.onchange = () => {
      const record = editRows.find(row => String(row.id) === picker.value);
      for (const [fieldName, key] of Object.entries(editMap)) {
        item.form.elements[fieldName].value = record?.[key] ?? "";
      }
    };
  }
  return item.finish();
}

function clear() {
  history.replaceState(null, "", location.pathname + location.hash.split("?")[0]);
}

function pageQuery() {
  const [page, query] = location.hash.slice(1).split("?");
  return [page, new URLSearchParams(query)];
}

function queryParams(values) {
  location.hash = pageQuery()[0] + "?" + new URLSearchParams(Object.entries(values).filter(([,value])=>value!==""));
}

function login() {
  const item = formCard("Acceso interno", "Ingresar", async form => {
    user = await api("login", values(form));
    // Cookies use a distinct name per instance; both tabs can stay signed in.
    const selectedCustomer=pageQuery()[1].get("customer");
    history.replaceState(null,"",branch && selectedCustomer?"#caja?customer="+encodeURIComponent(selectedCustomer):location.pathname);
    await render();
  });
  const username = field(item.form, "name", "Usuario");
  username.autocomplete = "username";
  const password = field(item.form, "password", "Contraseña", null, "password");
  password.autocomplete = "current-password";
  content.append(item.finish());
}

function productChoices(products) {
  return products.map(p => ({ id: p.id, name: p.sku + " · " + p.name }));
}

function basket(item, products, display, onChange) {
  const selected = new Map();
  const wrapper = el("div", undefined, "basket");
  const search = el("input");
  search.placeholder = "Buscar por nombre o SKU";
  search.setAttribute("aria-label", "Buscar producto");
  const select = el("select");
  select.setAttribute("aria-label", "Producto");
  const quantity = el("input");
  quantity.type = "number";
  quantity.min = "1";
  quantity.max = "1000000";
  quantity.value = "1";
  quantity.setAttribute("aria-label", "Unidades");
  const listing = el("div");
  function refreshSelect() {
    const previous = select.value;
    const query = search.value.toLowerCase();
    select.replaceChildren(new Option("Selecciona un producto", ""));
    for (const p of products) {
      if ((p.sku + " " + p.name).toLowerCase().includes(query)) {
        select.append(new Option(p.name + display(p), p.id));
      }
    }
    if ([...select.options].some(opt => opt.value === previous)) select.value = previous;
  }
  function redraw() {
    const items = [...selected].map(([id, quantity]) => {
      const product = products.find(p => p.id === id);
      const row = el("div", product.name + " · " + money.format(product.price * quantity / 100), "basket-row");
      const edit = el("input");
      edit.type="number"; edit.min=1; edit.max=1000000; edit.value=quantity;
      edit.setAttribute("aria-label","Cantidad de "+product.name);
      edit.onchange=()=>{ if (edit.checkValidity() && Number(edit.value)>0) { selected.set(id,Number(edit.value)); redraw(); } };
      row.append(edit);
      row.append(button("Quitar", () => { selected.delete(id); redraw(); }));
      return row;
    });
    const total = [...selected].reduce((sum, [id, qty]) => sum + products.find(p => p.id === id).price * qty, 0);
    const totalLine = el("strong", "Total estimado " + money.format(total / 100));
    listing.replaceChildren(...items, totalLine);
    onChange?.();
  }
  search.oninput = refreshSelect;
  const add = button("Agregar al carrito", () => {
    const id = Number(select.value);
    const qty = Number(quantity.value);
    if (!id || !quantity.checkValidity() || qty <= 0) throw new Error("Selecciona un producto y una cantidad válida.");
    selected.set(id, (selected.get(id) || 0) + qty);
    redraw();
  });
  wrapper.append(search, select, quantity, add, listing);
  item.form.append(wrapper);
  refreshSelect();
  redraw();
  return { lines: () => [...selected].map(([product, quantity]) => ({ product, quantity })), refreshSelect };
}

function tradeForm(name, endpoint, o) {
  let reference = crypto.randomUUID();
  let signature = "";
  const shop = endpoint === "shop";
  const item = formCard(name, shop ? "Confirmar y simular pago" : "Confirmar", async form => {
    const data = values(form, ["location", "customer", "supplier"]);
    data.lines = cart.lines();
    if (!data.lines.length) throw new Error("Agrega al menos un producto.");
    const next = JSON.stringify(data);
    if (next !== signature) reference = crypto.randomUUID();
    signature = next;
    const receipt = await api(endpoint, { ...data, id: reference });
    if (shop) history.replaceState(null, "", "#tienda?seguimiento=" + encodeURIComponent(receipt.codigo));
    await render(shop ? "Pedido " + receipt.estado + ". Código " + receipt.codigo : "Comprobante " + receipt.codigo);
    if (!shop) showReceipt(receipt,branch?"caja":"ventas",data.customer);
  });
  const locations = shop ? o.locations : o.locations.filter(l => l.id === (branch || user.location));
  const loc = field(item.form, "location", shop ? "Ubicación de despacho" : "Ubicación", locations, "number", { fixed: true });
  if (shop) {
    field(item.form,"guest","Nombre del comprador");
    const mode=field(item.form,"mode","Modalidad",[{id:"Retiro",name:"Retiro en sucursal"},{id:"Domicilio",name:"Despacho a domicilio"}],null,{fixed:true});
    field(item.form,"contact","Teléfono o correo de contacto");
    const address=field(item.form,"address","Dirección de entrega",null,"text",{optional:true});
    mode.onchange=()=>{address.required=mode.value==="Domicilio";address.parentElement.hidden=!address.required;};
    mode.onchange();
  } else {
    const search=field(item.form,"customerSearch","Buscar cliente",null,"search",{optional:true});
    const chooser=field(item.form,"customer","Cliente",o.customers,"number",{optional:true,placeholder:"Consumidor final",
      value:pageQuery()[1].get("customer")||""});
    search.oninput=()=>{
      for (const opt of chooser.options) {
        const customer=o.customers.find(item=>String(item.id)===opt.value);
        opt.hidden=Boolean(customer)&&![customer.name,customer.email,customer.phone,customer.identity].join(" ").toLowerCase().includes(search.value.toLowerCase());
      }
    };
    const newClient=el("details");
    newClient.append(el("summary","Registrar un cliente"));
    const entry=el("div",undefined,"controls");
    const name=field(entry,"newName","Nombre",null,"text",{optional:true});
    const phone=field(entry,"newPhone","Teléfono",null,"tel",{optional:true});
    const email=field(entry,"newEmail","Correo",null,"email",{optional:true});
    entry.append(button("Guardar y seleccionar cliente",async()=>{
      if (!name.value.trim()) throw new Error("Indica el nombre del cliente.");
      const data={name:name.value,phone:phone.value,email:email.value};
      const saved=await api(branch?"local-customer":"action/cliente",data);
      chooser.append(new Option(data.name,saved.id,true,true));
      o.customers.push({...data,id:saved.id});
      newClient.open=false;
    }));
    newClient.append(entry); item.form.append(newClient);
  }
  const cart = basket(item, o.products.filter(p=>p.active!==0), p => " · " + money.format(p.price / 100) +
    (shop ? " · " + (p.availability[loc.value] ?? 0) + " disponibles" : o.free ? " · " + (o.free[p.sku] ?? 0) + " disponibles" : ""));
  loc.onchange = cart.refreshSelect;
  return item.finish();
}

function command(label, operation, data) {
  return button(label, async () => {
    if (["despachar","entregar","recibir-transferencia"].includes(operation) && !window.confirm("¿Confirmar cambio de stock o entrega?")) return;
    await api("action/" + operation, data);
    await render("Operación completada.");
  });
}

function orderForms(o) {
  const result = [];
  for (const [label, action] of [["Despachar pedido", "despachar"], ["Cancelar pedido", "cancelar"], ["Cambiar ubicación de despacho", "redirigir"]]) {
    const fields = [["code", "Código de seguimiento"]];
    if (action === "redirigir") fields.push(["target", "Nuevo destino", o.locations]);
    if (action !== "despachar") fields.push(["reason", "Motivo"]);
    result.push(actionForm(label, action, fields));
  }
  return result;
}

async function drawBranch(current) {
  const [data, options] = await Promise.all([api("branch"), api("options")]);
  if (current !== renderVersion) return;
  const monitor = card("Conexión con la central");
  const badge = el("p", "", "sync-status");
  const history = el("div");
  const controls = el("div", undefined, "controls");
  for (const [key,label] of [["corte","Simular corte de 2 h"],["reconectar","Reconectar"],["sincronizar","Sincronizar ahora"],["perder-confirmacion","Perder próxima confirmación"]]) {
    controls.append(button(label, async () => {
      await api("branch/" + key, {});
      await refreshBranch?.();
    }));
  }
  const update = value => {
    const { sync, ...tables } = value;
    badge.textContent = (sync.cut ? "Corte simulado" : sync.connected ? "Conectada" : "Sin conexión") +
      " · " + sync.pending + " pendientes · " + sync.rejected + " rechazadas · Última sincronización " + (sync.at || "—");
    history.replaceChildren(...Object.entries(tables).map(([name, rows]) => grid(name, rows,
      name==="Historial de caja"?row=>[button("Ver comprobante",async()=>{showReceipt(await api("receipts/"+row.codigo),"caja");})]:null)));
  };
  monitor.append(badge, controls);
  update(data);
  refreshBranch = async () => {
    const data = await api("branch");
    if (current === renderVersion) update(data);
  };
  options.free=Object.fromEntries(data["Cupos locales"].filter(q=>q.estado==="Activo").map(q=>[q.sku,q.saldo]));
  content.replaceChildren(monitor, tradeForm("Nueva venta", "sale", options), history);
}

async function render(notice = "") {
  const current = ++renderVersion;
  refreshBranch = null;
  const [selected, query] = pageQuery();
  const pages = branch ? (user ? { caja: "Caja" } : { login: "Entrada a caja" }) : {
    tienda: "Tienda virtual",
    ...(user ? {
      ...(user.role === roles.gerente ? { panel: "Gerencia", incidencias: "Incidencias" } : {}),
      inventario: "Inventario", compras: "Compras", proveedores: "Proveedores", ventas: "Ventas y pedidos",
      ...(user.role === roles.oper ? { clientes: "Clientes" } : {}),
      ...(user.role === roles.admin ? { administracion: "Administración" } : {})
    } : { login: "Acceso interno" })
  };
  const page = Object.hasOwn(pages, selected) ? selected :
    branch ? Object.keys(pages)[0] : user ? user.role === roles.gerente ? "panel" : "inventario" : "tienda";
  if (!selected) history.replaceState(null, "", "#" + page);
  nav.replaceChildren();
  for (const [key, label] of Object.entries(pages)) {
    const link = el("a", label);
    link.href = "#" + key;
    if (key === page) link.setAttribute("aria-current", "page");
    nav.append(link);
  }
  if (!branch && user?.role === roles.oper && user.location === 2) {
    const link = el("a", "Abrir caja Norte");
    link.href = "http://127.0.0.1:8001";
    nav.append(link);
  }
  if (user) {
    nav.append(el("p", user.name + " · " + user.role, "instance"), button("Cerrar sesión", async () => {
      await api("logout", {});
      user = null;
      history.replaceState(null, "", location.pathname);
      await render();
    }));
  }
  title.textContent = pages[page];
  document.querySelector("#session").textContent=user ? user.name+" · "+user.role+" · "+
    ({2:"Sucursal Norte",3:"Sucursal Centro",4:"Sucursal Sur"}[user.location]||"Todas las ubicaciones") : "";
  message(notice);
  content.replaceChildren();
  try {
    if (page === "login") return login();
    if (page === "caja") return await drawBranch(current);
    if (page === "tienda") {
      const options = await api("shop");
      if (current !== renderVersion) return;
      const tracker = formCard("Consultar un pedido", "Consultar", form => queryParams({ seguimiento: form.elements.code.value.trim() }));
      field(tracker.form, "code", "Código de seguimiento", null, "text", { value: query.get("seguimiento") || "" });
      content.append(tradeForm("Carrito", "shop", options), grid("Disponibilidad por ubicación", options.products.map(p => ({
        sku: p.sku, producto: p.name, precio_centavos: p.price,
        ...Object.fromEntries(options.locations.map(l => [l.name,p.availability[l.id]]))
      }))), tracker.finish());
      if (query.has("seguimiento")) {
        const order = await api("track/" + encodeURIComponent(query.get("seguimiento")));
        if (current === renderVersion) {
          const {historial,...publicOrder}=order;
          content.append(grid("Seguimiento",[publicOrder]),grid("Historial del pedido",historial));
        }
      }
      return;
    }
    const [o, tables] = await Promise.all([api("options"), api("view/" + (page==="proveedores"?"compras":page) + "?" + new URLSearchParams([...query].filter(([,value])=>value!=="")))]);
    if (current !== renderVersion) return;
    const products = productChoices(o.products);
    const locationField = ["location","Ubicación",o.locations];
    const productField = ["product","Producto",products];
    const countField = ["amount","Cantidad",null,"number"];
    const ownLocation = o.locations.filter(l => l.id === user.location);
    const isAdmin = user.role === roles.admin;
    const isOperator = user.role === roles.oper;
    const management = {};
    if (page === "proveedores") {
      if (isAdmin) content.append(
        actionForm("Ficha de proveedor","proveedor",[
          ["name","Razón social"],["identity","Identificación"],["contact","Responsable"],["phone","Teléfono",null,"tel"],
          ["email","Correo",null,"email"],["address","Dirección"],["days","Plazo en días",null,"number",{min:0}],
          ["terms","Condiciones de pago"],["active","Estado",[{id:1,name:"Activo"},{id:0,name:"Inactivo"}],null,{fixed:true}]
        ],{},o.suppliers,{name:"name",identity:"tax_id",contact:"contact",phone:"phone",email:"email",address:"address",days:"lead_days",terms:"terms",active:"active"}),
        actionForm("Asociar producto y costo","asociar",[["supplier","Proveedor",o.suppliers],productField,
          ["code","Referencia del proveedor"],["amount","Costo unitario en centavos",null,"number",{min:0}]]));
      if (query.has("proveedor")) {
        const info=await api("suppliers/"+query.get("proveedor"));
        if (current!==renderVersion) return;
        const {productos,compras,...profile}=info;
        content.append(grid("Ficha del proveedor",[profile]),grid("Productos suministrados",productos.map(({cost,...p})=>({...p,costo_centavos:cost}))),
          grid("Compras del proveedor",compras,row=>[detailLink("Abrir orden","compras",{orden:row.id})]));
      }
      const listing=grid("Proveedores",tables.Proveedores,row=>[detailLink("Ver ficha","proveedores",{proveedor:row.id})]);
      filterTable(listing,tables.Proveedores,[["activo","Todos los estados",["1","0"]]]);
      content.append(listing);
      return;
    }
    if (page === "administracion") {
      content.append(
        actionForm("Cuenta nueva", "usuario", [
          ["name","Usuario"],["password","Contraseña",null,"password"],
          ["role","Rol",Object.values(roles).map(r => ({ id:r, name:r })), "text", { fixed:true }],
          ["location","Sucursal",o.locations.filter(l => l.id !== 1),"number",{ optional:true }]
        ]),
        actionForm("Configurar producto", "producto", [
          ["code","SKU"],["name","Nombre"],["amount","Precio en centavos",null,"number",{ min:0 }],
          ["minimum","Stock mínimo",null,"number",{ min:0 }],["description","Descripción",null,"text",{optional:true}],
          ["category","Categoría"],["brand","Marca"],["unit","Unidad de medida"],
          ["active","Estado",[{id:1,name:"Activo"},{id:0,name:"Inactivo"}],null,{fixed:true}]
        ], {}, o.products, { code:"sku",name:"name",amount:"price",minimum:"minimum",description:"description",category:"category",brand:"brand",unit:"unit",active:"active" }),

        actionForm("Asignar cupo offline", "cupo", [locationField, productField, countField])
      );
      management.Cuentas = row => row.activo && row.id !== user.id ? [command("Desactivar","desactivar",{id:row.id})] : [];
      management.Cupos = row => row.estado === "Activo" ? [command("Solicitar cierre","cerrar-cupo",{code:row.codigo})] : [];
    }
    if (page === "inventario") {
      if (isOperator) content.append(actionForm("Registrar conteo", "conteo", [productField,countField], {location:user.location}));
      if (isAdmin) for (const op of ["entrada","salida","ajuste"]) {
        content.append(actionForm("Registrar " + op,op,[locationField,productField,countField,["reason","Motivo"]]));
      }
    }
    if (page === "compras") {
      if (isOperator) content.append(purchaseBuilder(o,query),
        actionForm("Enviar desde bodega","transferir",[["target","Destino",ownLocation,"number",{fixed:true}],
          ["product","Producto",products,"number",{value:query.get("transferir")||""}],
          ["amount","Cantidad",null,"number",{min:1,value:query.get("cantidad")||""}]],{location:1}));
      if (query.has("orden")) {
        const detail = await api("purchases/"+query.get("orden"));
        if (current!==renderVersion) return;
        content.prepend(purchaseDetail(detail));
      }
      management["Órdenes de compra"] = row => [
        detailLink("Abrir orden","compras",{orden:row.id}),
        ...(isOperator && row.estado==="Borrador" ? [command("Enviar a aprobación","enviar-compra",{id:row.id})] : []),
        ...(user.role===roles.gerente && row.estado==="Pendiente de aprobación" ? [command("Aprobar","aprobar",{id:row.id})] : [])
      ];
      management.Proveedores=row=>[detailLink("Ver ficha","proveedores",{proveedor:row.id})];
      management.Transferencias = row => isOperator && row.estado === "En tránsito" ?
        [command("Recibir","recibir-transferencia",{id:row.id})] : [];
    }
    if (page === "ventas") {
      if (isOperator) {
        if (user.location !== 2) {
          const stock=await api("view/inventario");
          if (current!==renderVersion) return;
          o.free=Object.fromEntries(stock.Existencias.map(row=>[row.sku,row.disponible]));
          content.append(tradeForm("Nueva venta","sale",o));
        }
        content.append(...orderForms(o));
      }
      management.Operaciones=orderActions;
      if (query.has("comprobante")) {
        const receipt=await api("receipts/"+encodeURIComponent(query.get("comprobante")));
        if (current!==renderVersion) return;
        showReceipt(receipt,"ventas",receipt.cliente_id);
      }
      else {
        const link = el("a","Descargar ventas confirmadas (CSV)","download");
        link.href = "/api/contabilidad.csv";
        content.append(link);
      }
    }
    if (page === "clientes") {
      content.append(actionForm("Ficha de cliente","cliente",[["name","Nombre"],["identity","Identificación",null,"text",{optional:true}],
        ["phone","Teléfono",null,"tel",{optional:true}],["email","Correo",null,"email",{optional:true}],
        ["address","Agregar dirección",null,"text",{optional:true}]],{},
        o.customers,{name:"name",identity:"identity",phone:"phone",email:"email"}));
      management.Clientes=row=>[detailLink("Ver ficha","clientes",{customer:row.id})];
      if (query.has("customer")) {
        const info=await api("customers/"+query.get("customer"));
        if (current!==renderVersion) return;
        const {direcciones,notas,ventas,resumen,...profile}=info;
        content.prepend(grid("Resumen y datos de contacto",[{...profile,...resumen}]),grid("Direcciones",direcciones),
          grid("Ventas y pedidos activos",ventas,orderActions),grid("Observaciones de atención",notas),
          ...(user.location===2?[Object.assign(el("a","Vender en caja Norte","row-link"),{
            href:"http://127.0.0.1:8001/#caja?customer="+info.id
          })]:[detailLink("Nueva venta para este cliente","ventas",{customer:info.id})]),
          actionForm("Agregar observación","nota-cliente",[["reason","Observación"]],{id:info.id}));
      }
      const finder = formCard("Buscar cliente","Buscar",form => queryParams({customer:form.elements.customer.value}));
      const search = field(finder.form,"search","Buscar por nombre",null,"search",{optional:true});
      const dropdown = field(finder.form,"customer","Cliente",o.customers,"number",{value:query.get("customer")});
      search.oninput = () => {
        for (const opt of dropdown.options) opt.hidden = Boolean(opt.value) && !opt.text.toLowerCase().includes(search.value.toLowerCase());
      };
      content.append(finder.finish());
    }
    if (page === "panel") {
      const period = formCard("Período del reporte","Consultar",form => queryParams(values(form)));
      const today = new Date().toISOString().slice(0,10);
      field(period.form,"start","Desde",null,"date",{value:query.get("start") || today});
      field(period.form,"end","Hasta",null,"date",{value:query.get("end") || today});
      field(period.form,"site","Ubicación",o.locations,null,{optional:true,placeholder:"Todas las ubicaciones",value:query.get("site")||""});
      field(period.form,"channel","Canal",[{id:"Caja",name:"Caja"},{id:"Web",name:"Tienda"}],null,{optional:true,placeholder:"Todos los canales",value:query.get("channel")||""});
      const reportFilters={start:today,end:today,...Object.fromEntries(query)};
      management["Ventas por canal"]=row=>[detailLink("Ver ventas","ventas",{...reportFilters,channel:row.canal,confirmadas:"1"})];
      management.Indicadores=row=>{
        if (row.indicador==="Transacciones diarias") return [detailLink("Ver transacciones","ventas",{...reportFilters,confirmadas:"1"})];
        if (row.indicador==="Exactitud de inventario") return [detailLink("Ver conteos","inventario",{...reportFilters,conteos:"1"})];
        if (row.indicador==="Cancelaciones por falta de stock") return [detailLink("Ver pedidos web","ventas",{...reportFilters,channel:"Web"})];
        return [];
      };
      management["Pedidos por estado"]=row=>[detailLink("Ver operaciones","ventas",{...reportFilters,estado:row.estado})];
      management["Compras pendientes"]=row=>[detailLink("Ver orden","compras",{orden:row.id})];
      content.append(period.finish());
    }
    if (page === "incidencias") {
      management.Incidencias = row => row.estado === "Abierta" ? [command("Marcar revisada","revisar",{id:row.id})] : [];
    }
    if (page==="inventario" && query.has("producto")) {
      const movements=await api("products/"+query.get("producto")+"/history");
      if (current!==renderVersion) return;
      content.prepend(grid("Historial del producto",movements,row=>row.codigo?[detailLink("Ver comprobante","ventas",{comprobante:row.codigo})]:
        row.origen.startsWith("Compra ")?[detailLink("Ver compra","compras",{orden:row.origen.split(" ")[1]})]:
        row.origen.startsWith("Transferencia ")?[detailLink("Ver transferencia","compras",{transferencia:row.origen.split(" ")[1]})]:[]));
    }
    const stockActions=row=>{
      const actions=[detailLink("Movimientos","inventario",{producto:row.producto_id})];
      if (isOperator && row.alerta) {
        const qty=Math.max(1,row.minimo-row.disponible);
        if (row.en_bodega > 0) actions.push(detailLink("Transferir desde bodega","compras",
          {transferir:row.producto_id,cantidad:Math.min(qty,row.en_bodega)}));
        if (row.proveedor_sugerido) actions.push(detailLink("Compra sugerida","compras",
          {producto:row.producto_id,cantidad:qty,proveedor:row.proveedor_sugerido}));
      }
      return actions;
    };
    management.Existencias=stockActions;
    management["Stock bajo"]=stockActions;
    for (const [name, rows] of Object.entries(tables)) {
      if (query.has("conteos") && page==="inventario" && name!=="Conteos físicos") continue;
      const filtered=name==="Operaciones"&&query.has("estado")?rows.filter(row=>row.estado===query.get("estado")):
        name==="Operaciones"&&query.has("confirmadas")?rows.filter(row=>["Entregada","Despachada"].includes(row.estado)):
        name==="Transferencias"&&query.has("transferencia")?rows.filter(row=>String(row.id)===query.get("transferencia")):rows;
      const section=grid(name,filtered,management[name]);
      const keys=name==="Existencias"?["ubicacion","categoria","situacion","alerta"]:name==="Órdenes de compra"?["proveedor","estado"]:name==="Operaciones"?["canal","estado","cliente"]:[];
      if (filtered.length) filterTable(section,filtered,keys.map(key=>[key,"Todos · "+key,[...new Set(filtered.map(row=>row[key]).filter(Boolean))]]));
      content.append(section);
    }
  } catch (error) {
    if (current === renderVersion) message(error.message, true);
  }
}

window.addEventListener("hashchange", () => render());
setInterval(() => refreshBranch?.().catch(error => message(error.message,true)), 3000);
api("me").then(account => { user = account; }).catch(() => {}).finally(() => render());
