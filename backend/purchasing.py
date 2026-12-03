from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field

from .services import audit, canonical, fail, movement, record


class PurchaseLine(BaseModel):
    product: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1000000)
    cost: int | None = Field(default=None, ge=0, le=100000000)
    discount: int = Field(default=0, ge=0, le=100000000)


class Purchase(BaseModel):
    supplier: int = Field(gt=0)
    location: int = Field(gt=0)
    expected: date
    lines: list[PurchaseLine] = Field(min_length=1, max_length=100)


class Delivery(BaseModel):
    id: UUID
    reference: str = Field(min_length=1, max_length=100)
    lines: list[PurchaseLine] = Field(min_length=1, max_length=100)


def unique_lines(lines):
    if len(lines) != len({line.product for line in lines}):
        fail("Agrupa las cantidades del mismo producto.",422)


def prepare(db, data, actor):
    unique_lines(data.lines)
    supplier = record(db,"SELECT active FROM suppliers WHERE id=?",(data.supplier,))
    if not supplier[0]:
        fail("El proveedor está inactivo.")
    purchase = db.execute("""INSERT INTO purchases(location,supplier,state,expected,created)
        VALUES (?,?,'Borrador',?,CURRENT_TIMESTAMP)""",(data.location,data.supplier,str(data.expected))).lastrowid
    for line in data.lines:
        supplied = db.execute("""SELECT sp.cost,p.unit FROM supplier_products sp JOIN products p ON p.id=sp.product
            WHERE sp.supplier=? AND sp.product=? AND p.active=1""",(data.supplier,line.product)).fetchone()
        if supplied is None:
            fail("El proveedor no suministra todos los productos seleccionados.",422)
        cost = supplied["cost"] if line.cost is None else line.cost
        if line.discount > cost*line.quantity:
            fail("El descuento no puede superar el importe de la línea.",422)
        db.execute("""INSERT INTO purchase_lines(purchase,product,quantity,unit,cost,discount) VALUES (?,?,?,?,?,?)""",
                   (purchase,line.product,line.quantity,supplied["unit"],cost,line.discount))
    audit(db,actor,"Compra en borrador",purchase)
    return purchase


def receive(db, purchase, data, actor):
    unique_lines(data.lines)
    reference = data.reference.strip()
    if not reference:
        fail("Indica la referencia de entrega.",422)
    payload = canonical(sorted((line.product,line.quantity) for line in data.lines))
    previous = db.execute("""SELECT * FROM deliveries WHERE id=? OR (purchase=? AND reference=?)""",
                          (str(data.id),purchase,reference)).fetchall()
    if previous:
        if len(previous) != 1 or tuple(previous[0][key] for key in ("purchase","reference","fingerprint")) != (
            purchase,reference,payload
        ):
            fail("La referencia corresponde a otra recepción.")
        return {"id":previous[0]["id"],"estado":previous[0]["resulting_state"]}
    order = record(db,"SELECT location,state FROM purchases WHERE id=?",(purchase,))
    if order["state"] not in ("Aprobada","Recibida parcialmente"):
        fail("La orden no admite recepciones en este estado.")
    for line in data.lines:
        changed = db.execute("""UPDATE purchase_lines SET received=received+?
            WHERE purchase=? AND product=? AND quantity-received>=?""",
            (line.quantity,purchase,line.product,line.quantity))
        if not changed.rowcount:
            fail("La recepción supera la cantidad pendiente o incluye un producto ajeno.")
        movement(db,order["location"],line.product,line.quantity,f"Compra {purchase} / {reference}",actor)
    state = "Recibida parcialmente" if db.execute("""SELECT 1 FROM purchase_lines
        WHERE purchase=? AND received<quantity""",(purchase,)).fetchone() else "Recibida"
    db.execute("UPDATE purchases SET state=? WHERE id=?",(state,purchase))
    db.execute("""INSERT INTO deliveries(id,purchase,reference,actor,fingerprint,resulting_state) VALUES (?,?,?,?,?,?)""",
               (str(data.id),purchase,reference,actor,payload,state))
    db.executemany("INSERT INTO delivery_lines VALUES (?,?,?)",[(str(data.id),l.product,l.quantity) for l in data.lines])
    audit(db,actor,"Recepción de compra",f"{purchase} / {reference}")
    return {"id":str(data.id),"estado":state}


def change_purchase(db, order, action, actor, reason):
    states = {
        "enviar-compra": ({"Borrador"}, "Pendiente de aprobación"),
        "aprobar": ({"Pendiente de aprobación"}, "Aprobada"),
        "cancelar-compra": ({"Borrador","Pendiente de aprobación","Aprobada"}, "Cancelada"),
    }
    allowed,target = states[action]
    if order["state"] == target:
        return
    if order["state"] not in allowed:
        fail("La transición de compra ya no está disponible.")
    if action == "cancelar-compra" and not reason.strip():
        fail("Indica el motivo de cancelación.",422)
    db.execute("UPDATE purchases SET state=?,reason=? WHERE id=?",(target,reason.strip(),order["id"]))
    audit(db,actor,action,{"orden":order["id"],"motivo":reason})
