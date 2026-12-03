function detailLink(label, page, params) {
  const link = el("a",label,"row-link");
  link.href = "#" + page + "?" + new URLSearchParams(params);
  return link;
}

function filterTable(section, rows, filters) {
  const toolbar = el("div",undefined,"controls list-filters");
  const search = el("input");
  search.type = "search";
  search.placeholder = "Buscar en el listado";
  search.setAttribute("aria-label","Buscar en el listado");
  toolbar.append(search);
  const controls = filters.map(([key,label,choices]) => {
    const select = el("select");
    select.setAttribute("aria-label",label);
    select.append(new Option(label,""));
    for (const value of choices) select.append(new Option(value,value));
    toolbar.append(select);
    return [key,select];
  });
  const entries = [...section.querySelectorAll("tbody tr")];
  const apply = () => {
    const searchValue = search.value.trim().toLowerCase();
    rows.forEach((row,index) => {
      entries[index].hidden = !Object.values(row).some(value => String(value ?? "").toLowerCase().includes(searchValue)) ||
        controls.some(([key,select]) => select.value && String(row[key] ?? "") !== select.value);
    });
  };
  search.oninput = apply;
  for (const [,select] of controls) select.onchange = apply;
  section.insertBefore(toolbar,section.children[1]);
}

function purchaseBuilder(o, query) {
  const item = formCard("Borrador de compra","Guardar borrador", async form => {
    const data = values(form,["supplier","location"]);
    data.lines = [...lines.values()].map(({product,quantity,cost,discount}) => ({product,quantity,cost,discount}));
    if (!data.lines.length) throw new Error("Agrega productos del proveedor.");
    const result = await api("purchases",data);
    queryParams({orden:result.id});
  });
  const supplier = field(item.form,"supplier","Proveedor",o.suppliers.filter(s=>s.active),null,{value:query.get("proveedor")||""});
  field(item.form,"location","Destino",o.locations.filter(l=>l.id===user.location || l.id===1),null,{fixed:true,value:user.location});
  field(item.form,"expected","Fecha prevista",null,"date",{value:new Date().toISOString().slice(0,10)});
  const editor = el("div",undefined,"basket");
  const select = el("select");
  select.setAttribute("aria-label","Producto suministrado");
  const units = el("input");
  units.type="number"; units.min=1; units.value=query.get("cantidad")||1;
  units.setAttribute("aria-label","Cantidad solicitada");
  const cost = el("input");
  cost.type="number"; cost.min=0;
  cost.setAttribute("aria-label","Costo pactado en centavos");
  select.onchange=()=>{cost.value=supplied.find(p=>String(p.id)===select.value)?.cost ?? "";};
  const discount = el("input");
  discount.type="number"; discount.min=0; discount.value=0;
  discount.setAttribute("aria-label","Descuento de línea en centavos");
  const preview = el("div");
  const lines = new Map();
  let supplied = [];
  const update = () => {
    const nodes = [...lines.values()].map(line => {
      const row = el("div",line.name + " · " + line.quantity + " " + line.unit +
        " · " + money.format((line.cost*line.quantity-line.discount)/100),"basket-row");
      row.append(button("Quitar " + line.name,() => { lines.delete(line.product); update(); }));
      return row;
    });
    nodes.push(el("strong","Total " + money.format([...lines.values()].reduce((sum,line)=>sum+line.cost*line.quantity-line.discount,0)/100)));
    preview.replaceChildren(...nodes);
  };
  const add = button("Agregar o actualizar línea", () => {
    const product = supplied.find(entry => String(entry.id)===select.value);
    const quantity = Number(units.value);
    const value = Number(discount.value);
    const price = cost.value==="" ? product?.cost : Number(cost.value);
    if (!product || !Number.isInteger(quantity) || quantity<1 || !Number.isInteger(value) || value<0 || !Number.isInteger(price) || price<0 || value>price*quantity) {
      throw new Error("Revisa el producto, la cantidad y el descuento.");
    }
    lines.set(product.id,{...product,product:product.id,quantity,cost:price,discount:value});
    update();
  });
  const load = async () => {
    const requested=supplier.value;
    const source = requested ? (await api("suppliers/"+requested)).productos : [];
    if (requested !== supplier.value) return;
    supplied = source;
    lines.clear();
    select.replaceChildren(new Option("Selecciona un producto",""),...supplied.map(p=>new Option(
      p.name + " · " + p.unit + " · " + money.format(p.cost/100),p.id)));
    if (query.has("producto")) select.value=query.get("producto");
    select.onchange();
    update();
  };
  supplier.onchange=()=>load().catch(error=>message(error.message,true));
  if (supplier.value) supplier.onchange();
  editor.append(select,units,cost,discount,add,preview);
  item.form.append(editor);
  return item.finish();
}

function purchaseDetail(order) {
  const box = card("Orden de compra #" + order.id + " · " + order.state);
  box.append(el("p",order.proveedor + " · " + order.destino + " · Entrega prevista " + (order.expected||"—") +
    " · Total " + money.format(order.total_centavos/100)));
  if (order.reason) box.append(el("p",order.reason));
  box.append(grid("Líneas de la orden",order.lineas),grid("Recepciones",order.recepciones));
  if (user.role===roles.oper && ["Aprobada","Recibida parcialmente"].includes(order.state)) {
    const item = formCard("Registrar recepción parcial o total","Confirmar recepción",async form => {
      const data = values(form);
      const lines = order.lineas.map(row=>({product:row.producto_id,quantity:Number(data["line-"+row.producto_id]||0)}))
        .filter(row=>row.quantity>0);
      if (!lines.length) throw new Error("Indica cuántas unidades llegaron.");
      if (!window.confirm("¿Registrar estas unidades en el inventario?")) return;
      await api("purchases/"+order.id+"/deliveries",{id:crypto.randomUUID(),reference:data.reference,lines});
      await render("Recepción confirmada.");
    });
    field(item.form,"reference","Referencia de entrega");
    for (const line of order.lineas.filter(line=>line.pendientes>0)) {
      const input = field(item.form,"line-"+line.producto_id,line.producto+" (pendientes "+line.pendientes+")",null,"number",{min:0,value:0});
      input.max=line.pendientes;
    }
    box.append(item.finish());
  }
  if (user.role===roles.oper && ["Borrador","Pendiente de aprobación","Aprobada"].includes(order.state)) {
    box.append(actionForm("Cancelar orden","cancelar-compra",[["reason","Motivo"]],{id:order.id}));
  }
  return box;
}

function showReceipt(receipt, page, customer) {
  const box=card("Comprobante");
  box.append(el("p",receipt.codigo + " · " + receipt.estado + " · " + money.format(receipt.total_centavos/100)));
  if (receipt.state==="Pendiente") box.append(el("p","El seguimiento en línea estará disponible después de sincronizar."));
  box.append(button("Copiar código",async()=>{await navigator.clipboard.writeText(receipt.codigo); message("Código copiado.");}));
  if (!branch) box.append(detailLink("Seguimiento público","tienda",{seguimiento:receipt.codigo}));
  if (customer && user?.role===roles.oper) box.append(detailLink("Ficha del cliente","clientes",{customer}));
  box.append(grid("Detalle",receipt.lineas));
  content.prepend(box);
}

function orderActions(row) {
  const operations = [];
  if (row.canal==="Web" && user.role===roles.oper) {
    const action = {"Confirmada":["Preparar","preparar"],"En preparación":row.modalidad==="Retiro"?
      ["Marcar lista","lista-retiro"]:["Despachar","despachar"],"Lista para retiro":["Entregar","entregar"],
      "Despachada":["Entregar","entregar"]}[row.estado];
    if (action) operations.push(command(action[0],action[1],{code:row.codigo}));
  }
  return [detailLink("Comprobante","ventas",{comprobante:row.codigo}),...operations];
}
