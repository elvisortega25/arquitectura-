from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from .services import (
    audit, available, create_order, dispatch, fail, movement, priced_lines,
    receive_transfer, record, set_fulfillment, Line
)
from .purchasing import change_purchase
from .storage import ADMIN, MANAGER, OPERATOR, password_hash, rows


class Action(BaseModel):
    name: str = Field(default="", max_length=120)
    code: str = Field(default="", max_length=120)
    contact: str = Field(default="", max_length=120)
    reason: str = Field(default="", max_length=250)
    password: str = Field(default="", max_length=128)
    role: Literal["Administrador", "Gerente", "Secretaria de operaciones"] = OPERATOR
    id: int | None = Field(default=None, gt=0)
    location: int | None = Field(default=None, gt=0)
    target: int | None = Field(default=None, gt=0)
    product: int | None = Field(default=None, gt=0)
    supplier: int | None = Field(default=None, gt=0)
    amount: int = Field(default=0, ge=-1000000, le=100000000)
    minimum: int = Field(default=0, ge=0, le=1000000)
    identity: str = Field(default="", max_length=30)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=120)
    address: str = Field(default="", max_length=250)
    terms: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=250)
    category: str = Field(default="Despensa", max_length=80)
    brand: str = Field(default="Andina", max_length=80)
    unit: str = Field(default="unidad", max_length=40)
    active: int = Field(default=1, ge=0, le=1)
    days: int = Field(default=0, ge=0, le=365)
    lines: list[Line] = Field(default_factory=list, max_length=100)


def require(user, *roles):
    if user["role"] not in roles:
        fail("Tu perfil no tiene permiso para esta operación.", 403)


def scope(user, location):
    if user["role"] == OPERATOR and user["location"] != location:
        fail("Ubicación fuera de tu alcance.", 403)


def purchase_scope(user, location):
    if location != 1:
        scope(user,location)


def text(value):
    if not value.strip():
        fail("Completa los campos obligatorios.", 422)
    return value.strip()


def operate(db, user, operation, a):
    actor = user["name"]
    result = a.id or a.code
    if operation == "usuario":
        require(user, ADMIN)
        if len(a.password) < 10:
            fail("La contraseña debe tener al menos diez caracteres.", 422)
        if a.role == OPERATOR and a.location not in (2, 3, 4):
            fail("Asigna una sucursal operativa.", 422)
        result = db.execute("INSERT INTO users(name,password,role,location) VALUES (?,?,?,?)",
                            (text(a.name), password_hash(a.password), a.role,
                             a.location if a.role == OPERATOR else None)).lastrowid
    elif operation == "desactivar":
        require(user, ADMIN)
        if a.id == user["id"]:
            fail("No puedes desactivar tu propia cuenta.")
        record(db, "SELECT id FROM users WHERE id=?", (a.id,))
        db.execute("UPDATE users SET active=0 WHERE id=?", (a.id,))
        db.execute("DELETE FROM sessions WHERE user=?", (a.id,))
    elif operation == "producto":
        require(user, ADMIN)
        if a.amount < 0:
            fail("El precio debe ser positivo o cero.", 422)
        values = (text(a.code), text(a.name), a.amount, a.minimum, a.description, text(a.category), text(a.brand), text(a.unit), a.active)
        if a.id:
            record(db, "SELECT id FROM products WHERE id=?", (a.id,))
            db.execute("UPDATE products SET sku=?,name=?,price=?,minimum=?,description=?,category=?,brand=?,unit=?,active=? WHERE id=?", (*values,a.id))
        else:
            result = db.execute("INSERT INTO products(sku,name,price,minimum,description,category,brand,unit,active) VALUES (?,?,?,?,?,?,?,?,?)", values).lastrowid
    elif operation in ("proveedor", "cliente"):
        require(user, ADMIN if operation == "proveedor" else OPERATOR)
        table = "suppliers" if operation == "proveedor" else "customers"
        if operation == "proveedor":
            names = "name,contact,tax_id,phone,email,address,lead_days,terms,active"
            values = (text(a.name),a.contact,a.identity,a.phone,a.email,a.address,a.days,a.terms,a.active)
        else:
            names = "name,contact,identity,phone,email"
            values = (text(a.name),a.contact,a.identity,a.phone,a.email)
        if a.id:
            record(db, f"SELECT id FROM {table} WHERE id=?", (a.id,))
            assignments = ",".join(column+"=?" for column in names.split(","))
            db.execute(f"UPDATE {table} SET {assignments} WHERE id=?", (*values,a.id))
        else:
            bindings = ",".join("?" for _ in values)
            result = db.execute(f"INSERT INTO {table}({names}) VALUES ({bindings})", values).lastrowid
        if operation == "proveedor" and a.product:
            db.execute("INSERT OR IGNORE INTO supplier_products(supplier,product) VALUES (?,?)", (result,a.product))
        if operation == "cliente" and a.address.strip():
            db.execute("INSERT OR IGNORE INTO customer_addresses(customer,address) VALUES (?,?)",
                       (result,a.address.strip()))
    elif operation == "asociar":
        require(user,ADMIN)
        if not a.supplier or not a.product or a.amount < 0:
            fail("Selecciona proveedor, producto y costo válido.",422)
        db.execute("""INSERT INTO supplier_products(supplier,product,reference,cost) VALUES (?,?,?,?)
            ON CONFLICT(supplier,product) DO UPDATE SET reference=excluded.reference,cost=excluded.cost""",
            (a.supplier,a.product,text(a.code),a.amount))
        result = a.supplier
    elif operation == "nota-cliente":
        require(user,OPERATOR)
        record(db,"SELECT id FROM customers WHERE id=?",(a.id,))
        result=db.execute("INSERT INTO customer_notes(customer,note,actor) VALUES (?,?,?)",
                          (a.id,text(a.reason),actor)).lastrowid
    elif operation == "cupo":
        require(user, ADMIN)
        if a.location not in (2, 3, 4) or not a.product or not 0 < a.amount <= 1000000:
            fail("Indica una sucursal, producto y cupo positivo.", 422)
        if available(db, a.location, a.product)[3] < a.amount:
            fail("Disponibilidad insuficiente para apartar el cupo.")
        result = str(uuid4())
        db.execute("INSERT INTO quotas VALUES (?,?,?,?,'Activo')", (result,a.location,a.product,a.amount))
    elif operation == "cerrar-cupo":
        require(user, ADMIN)
        record(db, "SELECT id FROM quotas WHERE id=?", (a.code,))
        db.execute("UPDATE quotas SET state='Bloqueado' WHERE id=? AND state='Activo'", (a.code,))
    elif operation in ("ajuste", "entrada", "salida", "conteo"):
        require(user, OPERATOR if operation == "conteo" else ADMIN)
        scope(user, a.location)
        if not a.location or not a.product:
            fail("Selecciona ubicación y producto.", 422)
        stock, _, _, free = available(db, a.location, a.product)
        if operation == "conteo":
            if a.amount < 0:
                fail("Un conteo no puede ser negativo.", 422)
            result = db.execute("INSERT INTO counts(location,product,recorded,counted,actor) VALUES (?,?,?,?,?)",
                                (a.location,a.product,stock,a.amount,actor)).lastrowid
        else:
            if operation != "ajuste" and a.amount <= 0:
                fail("Indica una cantidad positiva.", 422)
            delta = -a.amount if operation == "salida" else a.amount
            if not delta or delta < -free:
                fail("El movimiento supera la disponibilidad o es cero.")
            reason = text(a.reason)
            movement(db, a.location, a.product, delta, f"{operation}: {reason}", actor)
            result = reason
    elif operation in ("aprobar", "enviar-compra", "cancelar-compra"):
        require(user, MANAGER if operation == "aprobar" else OPERATOR)
        order = record(db, "SELECT * FROM purchases WHERE id=?", (a.id,))
        purchase_scope(user, order["location"])
        change_purchase(db,order,operation,actor,a.reason)
        return {"id":a.id}
    elif operation == "transferir":
        require(user, OPERATOR)
        scope(user, a.target)
        if a.location != 1 or not a.product or not 0 < a.amount <= 1000000:
            fail("Solo se permiten salidas desde la bodega hacia tu sucursal.", 422)
        if available(db, a.location, a.product)[3] < a.amount:
            fail("Unidades insuficientes en bodega.")
        result = db.execute("INSERT INTO transfers(source,target,product,quantity,state) VALUES (?,?,?,?,'En tránsito')",
                            (a.location,a.target,a.product,a.amount)).lastrowid
        movement(db,a.location,a.product,-a.amount,f"Transferencia {result}",actor)
    elif operation == "recibir-transferencia":
        require(user, OPERATOR)
        entry = record(db, "SELECT * FROM transfers WHERE id=?", (a.id,))
        scope(user, entry["target"])
        receive_transfer(db,a.id,actor)
    elif operation in ("despachar", "cancelar", "redirigir", "preparar", "lista-retiro", "entregar"):
        require(user, OPERATOR)
        order = record(db, "SELECT * FROM orders WHERE (id=? OR tracking=?) AND channel='Web'", (a.code,a.code))
        a = a.model_copy(update={"code":order["id"]})
        result = order["tracking"]
        scope(user, order["location"])
        if operation == "despachar":
            if order["mode"]=="Retiro" or order["fulfillment"] not in ("En preparación","Despachada","Entregada"):
                fail("Prepara primero un pedido a domicilio.")
            dispatch(db,a.code,actor)
        elif operation in ("preparar","lista-retiro","entregar"):
            state = order["fulfillment"]
            target = {"preparar":"En preparación","lista-retiro":"Lista para retiro","entregar":"Entregada"}[operation]
            if state != target:
                if operation=="preparar" and state=="Confirmada":
                    set_fulfillment(db,a.code,target)
                elif operation=="lista-retiro" and state=="En preparación" and order["mode"]=="Retiro":
                    set_fulfillment(db,a.code,target)
                elif operation=="entregar" and state=="Lista para retiro":
                    dispatch(db,a.code,actor)
                elif operation=="entregar" and state=="Despachada":
                    set_fulfillment(db,a.code,target)
                else:
                    fail("El pedido no admite este cambio de estado.")
        elif operation == "cancelar" and order["state"] == "Cancelado":
            return result
        else:
            if order["state"] != "Reservado":
                fail("Solo se puede modificar un pedido reservado.")
            reason = text(a.reason)
            if operation == "cancelar":
                db.execute("DELETE FROM reservations WHERE order_id=?", (a.code,))
                db.execute("UPDATE orders SET state='Cancelado' WHERE id=?", (a.code,))
                set_fulfillment(db,a.code,"Cancelada",reason)
            else:
                if not record(db, "SELECT web FROM locations WHERE id=?", (a.target,))[0] or a.target == order["location"]:
                    fail("Selecciona otra ubicación habilitada para despacho.")
                for line in db.execute("SELECT * FROM reservations WHERE order_id=?", (a.code,)):
                    if available(db,a.target,line["product"])[3] < line["quantity"]:
                        fail("Disponibilidad insuficiente en el destino.")
                db.execute("UPDATE orders SET location=? WHERE id=?", (a.target,a.code))
                set_fulfillment(db,a.code,order["fulfillment"],reason)
    elif operation == "revisar":
        require(user, MANAGER)
        record(db, "SELECT id FROM incidents WHERE id=?", (a.id,))
        db.execute("UPDATE incidents SET state='Revisada' WHERE id=?", (a.id,))
    else:
        fail("Operación desconocida.", 404)
    audit(db, actor, operation, {"id": result, "motivo": a.reason})
    return {"id": result}


def reserve(db, order):
    code = str(order.id)
    lines = priced_lines(db, order.lines)
    existing = db.execute("SELECT * FROM orders WHERE id=?", (code,)).fetchone()
    if existing:
        stored = rows(db, "SELECT product,quantity FROM order_lines WHERE order_id=?", (code,))
        if (existing["channel"],existing["guest"],existing["mode"],existing["contact"],existing["address"]) == (
            "Web",order.guest.strip(),order.mode,order.contact.strip(),order.address.strip()
        ) and {
            r["product"]: r["quantity"] for r in stored
        } == {p:q for p,q,_ in lines}:
            return code
        fail("La referencia corresponde a otro pedido.")
    if not record(db, "SELECT web FROM locations WHERE id=?", (order.location,))[0]:
        fail("La ubicación no admite despacho web.")
    if order.mode not in ("Retiro","Domicilio"):
        fail("Selecciona retiro o entrega a domicilio.",422)
    if not order.contact.strip() or (order.mode=="Domicilio" and not order.address.strip()):
        fail("Completa el contacto y la dirección requerida.",422)
    for product, quantity, _ in lines:
        if not record(db,"SELECT active FROM products WHERE id=?",(product,))[0]:
            fail("Un producto del pedido está inactivo.")
        if available(db,order.location,product)[3] < quantity:
            fail("Stock insuficiente para confirmar el pedido.")
    create_order(db,code,"Web",order.location,lines,guest=text(order.guest),mode=order.mode,
                 contact=order.contact.strip(),address=order.address.strip())
    audit(db,"Invitado","Pedido reservado y pago simulado",code)
    return code
