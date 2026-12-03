import json
import uuid
from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field


class Line(BaseModel):
    product: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1000000)


class Order(BaseModel):
    id: uuid.UUID
    location: int = Field(gt=0)
    lines: list[Line] = Field(min_length=1, max_length=100)
    customer: int | None = Field(default=None, gt=0)
    guest: str = Field(default="", max_length=120)
    mode: Literal["Inmediata", "Retiro", "Domicilio"] | None = None
    contact: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=250)


class SyncLine(Line):
    quota: str = Field(min_length=1, max_length=100)
    price: int = Field(ge=0, le=100000000)


class CustomerProfile(BaseModel):
    name: str = Field(min_length=1,max_length=120)
    phone: str = Field(default="",max_length=40)
    email: str = Field(default="",max_length=120)


class Event(BaseModel):
    id: uuid.UUID
    actor: str = Field(min_length=1, max_length=80)
    lines: list[SyncLine] = Field(min_length=1, max_length=100)
    customer: int | None = Field(default=None, gt=0)
    created: str = Field(max_length=40)
    tracking: str | None = Field(default=None, pattern=r"^CA-[A-F0-9]{32}$")
    customer_record: CustomerProfile | None = None

    @property
    def valid_date(self):
        try:
            datetime.strptime(self.created, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return False
        return True


def fail(message, code=409):
    raise HTTPException(code, message)


def record(db, sql, args=()):
    row = db.execute(sql, args).fetchone()
    if row is None:
        fail("Registro inexistente.", 404)
    return row


def audit(db, actor, operation, details):
    db.execute("INSERT INTO audit(actor,operation,details) VALUES (?,?,?)",
               (actor, operation, str(details)))


def available(db, location, product):
    stock = db.execute("SELECT stock FROM inventory WHERE location=? AND product=?", (location, product)).fetchone()
    reserved = db.execute("""SELECT COALESCE(SUM(r.quantity),0) FROM reservations r
        JOIN orders o ON o.id=r.order_id WHERE o.location=? AND r.product=?""", (location, product)).fetchone()[0]
    offline = db.execute("""SELECT COALESCE(SUM(remaining),0) FROM quotas
        WHERE location=? AND product=? AND state!='Cerrado'""", (location, product)).fetchone()[0]
    physical = stock[0] if stock else 0
    return physical, reserved, offline, physical - reserved - offline


def movement(db, location, product, delta, origin, actor):
    db.execute("INSERT OR IGNORE INTO inventory VALUES (?,?,0)", (location, product))
    db.execute("UPDATE inventory SET stock=stock+? WHERE location=? AND product=?", (delta, location, product))
    db.execute("INSERT INTO movements(location,product,delta,origin,actor) VALUES (?,?,?,?,?)",
               (location, product, delta, origin, actor))


def priced_lines(db, lines):
    if len({line.product for line in lines}) != len(lines):
        fail("Combina las cantidades de cada producto.", 422)
    return [(line.product, line.quantity, record(db, "SELECT price FROM products WHERE id=?", (line.product,))[0])
            for line in lines]


def new_tracking():
    return "CA-" + uuid.uuid4().hex.upper()


def create_order(db, code, channel, location, lines, customer=None, guest="", *,
                 tracking=None, mode=None, contact="", address=""):
    state, fulfillment = ("Reservado", "Confirmada") if channel == "Web" else ("Confirmado", "Entregada")
    tracking = tracking or new_tracking()
    db.execute("""INSERT INTO orders(id,channel,location,customer,guest,state,tracking,mode,fulfillment,contact,address)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (code,channel,location,customer,guest,state,tracking,mode or ("Domicilio" if channel=="Web" else "Inmediata"),
         fulfillment,contact,address))
    db.execute("INSERT INTO order_history(order_id,state) VALUES (?,?)", (code,fulfillment))
    for product, quantity, price in lines:
        db.execute("INSERT INTO order_lines VALUES (?,?,?,?)", (code, product, quantity, price))
        if channel == "Web":
            db.execute("INSERT INTO reservations VALUES (?,?,?)", (code, product, quantity))
    return tracking


def set_fulfillment(db, code, state, reason=""):
    db.execute("UPDATE orders SET fulfillment=?,reason=? WHERE id=?", (state,reason,code))
    db.execute("INSERT INTO order_history(order_id,state,reason) VALUES (?,?,?)", (code,state,reason))


def receipt(db, code):
    order = dict(record(db, """SELECT id,tracking codigo,channel canal,mode modalidad,fulfillment estado,
        created fecha,customer cliente_id FROM orders WHERE id=?""", (code,)))
    from .storage import rows
    order["lineas"] = rows(db, """SELECT p.name producto,d.quantity cantidad,d.price precio_centavos,
        d.quantity*d.price subtotal_centavos FROM order_lines d JOIN products p ON p.id=d.product
        WHERE d.order_id=? ORDER BY p.name""", (code,))
    order["total_centavos"] = sum(line["subtotal_centavos"] for line in order["lineas"])
    return order


def dispatch(db, code, actor):
    order = record(db, "SELECT * FROM orders WHERE id=?", (code,))
    if order["state"] == "Despachado":
        return
    if order["state"] != "Reservado":
        fail("El pedido no tiene una reserva activa.")
    for line in db.execute("SELECT * FROM reservations WHERE order_id=?", (code,)):
        movement(db, order["location"], line["product"], -line["quantity"], code, actor)
    db.execute("DELETE FROM reservations WHERE order_id=?", (code,))
    db.execute("UPDATE orders SET state='Despachado' WHERE id=?", (code,))
    set_fulfillment(db,code,"Entregada" if order["mode"]=="Retiro" else "Despachada")


def receive_purchase(db, purchase, actor):
    order = record(db, "SELECT * FROM purchases WHERE id=?", (purchase,))
    if order["state"] == "Recibida":
        return
    if order["state"] != "Aprobada":
        fail("La compra requiere aprobación.")
    for line in db.execute("SELECT * FROM purchase_lines WHERE purchase=?", (purchase,)):
        movement(db, order["location"], line["product"], line["quantity"], f"Compra {purchase}", actor)
    db.execute("UPDATE purchase_lines SET received=quantity WHERE purchase=?", (purchase,))
    db.execute("UPDATE purchases SET state='Recibida' WHERE id=?", (purchase,))


def receive_transfer(db, transfer, actor):
    order = record(db, "SELECT * FROM transfers WHERE id=?", (transfer,))
    if order["state"] == "Recibida":
        return
    movement(db, order["target"], order["product"], order["quantity"], f"Transferencia {transfer}", actor)
    db.execute("UPDATE transfers SET state='Recibida' WHERE id=?", (transfer,))


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def apply_event(db, location, event):
    code = str(event.id)
    payload = canonical(event.model_dump(mode="json",exclude_none=True))
    if event.customer is None:
        payload = canonical({**json.loads(payload),"customer":None})
    prior = db.execute("SELECT * FROM events WHERE id=?", (code,)).fetchone()
    if prior and (prior["location"], prior["payload"]) == (location, payload):
        return {"id": code, "state": prior["state"], "reason": prior["reason"]}
    reason = ""
    if prior:
        reason = "Identificador reutilizado con otros datos."
    elif db.execute("SELECT 1 FROM orders WHERE id=?", (code,)).fetchone():
        reason = "El identificador pertenece a otro pedido."
    elif event.tracking and db.execute("SELECT 1 FROM orders WHERE tracking=?", (event.tracking,)).fetchone():
        reason = "Código de seguimiento duplicado."
    elif not event.valid_date:
        reason = "Fecha de origen inválida."
    elif len({line.product for line in event.lines}) != len(event.lines):
        reason = "Productos duplicados."
    elif not db.execute("SELECT 1 FROM users WHERE name=? AND location=? AND role='Secretaria de operaciones'",
                        (event.actor,location)).fetchone():
        reason = "Usuario de origen desconocido para la sucursal."
    elif event.customer and not db.execute("SELECT 1 FROM customers WHERE id=?", (event.customer,)).fetchone() and not (
        event.customer >= (1<<51) and event.customer_record
    ):
        reason = "Cliente desconocido."
    else:
        for line in event.lines:
            quota = db.execute("""SELECT * FROM quotas WHERE id=? AND location=? AND product=?
                AND state!='Cerrado' AND remaining>=?""", (line.quota, location, line.product, line.quantity)).fetchone()
            if quota is None:
                reason = "Cupo inexistente o insuficiente para el origen."
                break
    if reason:
        db.execute("INSERT OR IGNORE INTO incidents(location,event,payload,reason) VALUES (?,?,?,?)",
                   (location, code, payload, reason))
        state = "Rechazado"
    else:
        if event.customer_record and event.customer and event.customer >= (1<<51):
            profile=event.customer_record
            db.execute("INSERT OR IGNORE INTO customers(id,name,contact,phone,email) VALUES (?,?,?,?,?)",
                       (event.customer,profile.name,profile.email,profile.phone,profile.email))
        create_order(db, code, "Caja", location, [(l.product,l.quantity,l.price) for l in event.lines], event.customer,tracking=event.tracking or code)
        db.execute("UPDATE orders SET created=? WHERE id=?", (event.created, code))
        db.execute("UPDATE order_history SET created=? WHERE order_id=?", (event.created, code))
        for line in event.lines:
            db.execute("UPDATE quotas SET remaining=remaining-? WHERE id=?", (line.quantity, line.quota))
            movement(db, location, line.product, -line.quantity, code, event.actor)
        audit(db, event.actor, "Venta sincronizada", code)
        state = "Sincronizado"
    if prior is None:
        db.execute("INSERT INTO events(id,location,payload,state,reason) VALUES (?,?,?,?,?)",
                   (code, location, payload, state, reason))
    return {"id": code, "state": state, "reason": reason}
