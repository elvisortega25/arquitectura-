import hmac
import json
import threading
from datetime import datetime, timezone

import httpx
from pydantic import BaseModel, Field

from .services import Event, apply_event, audit, canonical, create_order, fail, record, new_tracking, receipt
from .storage import OPERATOR, rows, transaction


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Batch(BaseModel):
    events: list[Event] = Field(default_factory=list, max_length=100)
    closed: list[str] = Field(default_factory=list, max_length=500)
    pending: int = Field(default=0, ge=0)


def exchange_batch(path, keys, location, batch, authorization):
    key = keys.get(str(location))
    if not key or not hmac.compare_digest(authorization.encode(), ("Bearer " + key).encode()):
        fail("Origen de sincronización no autorizado.", 401)
    with transaction(path, True) as db:
        results = [apply_event(db, location, event) for event in batch.events]
        for quota in batch.closed:
            changed = db.execute("""UPDATE quotas SET state='Cerrado',remaining=0
                WHERE id=? AND location=? AND state='Bloqueado'""", (quota, location))
            if changed.rowcount:
                audit(db, f"Sucursal {location}", "Cierre de cupo confirmado", quota)
        synced_at = now()
        db.execute("INSERT OR IGNORE INTO sync_receipts VALUES (?,?,?)",(location,synced_at,batch.pending))
        db.execute("""INSERT INTO sync_state VALUES (?,?,?) ON CONFLICT(location)
            DO UPDATE SET last_sync=excluded.last_sync,pending=excluded.pending""",
                   (location, synced_at, batch.pending))
        return {
            "results": results,
            "products": rows(db, "SELECT * FROM products"),
            "customers": rows(db, "SELECT * FROM customers"),
            "quotas": rows(db, "SELECT * FROM quotas WHERE location=?", (location,)),
            "operators": rows(db, "SELECT * FROM users WHERE location=? AND role=?", (location, OPERATOR)),
            "at": synced_at,
        }


def local_sale(db, order, user, location):
    identifier = str(order.id)
    if order.location != location:
        fail("Ubicación fuera de tu alcance.", 403)
    existing = db.execute("SELECT * FROM events WHERE id=?", (identifier,)).fetchone()
    lines = {line.product: line.quantity for line in order.lines}
    if len(lines) != len(order.lines):
        fail("Combina las cantidades de cada producto.", 422)
    if existing:
        event = Event.model_validate_json(existing["payload"])
        if (event.actor, event.customer, {line.product: line.quantity for line in event.lines}) != (
            user["name"], order.customer, lines
        ):
            fail("La referencia pertenece a otra venta.")
        return {**receipt(db,identifier),"state":existing["state"]}
    event_lines = []
    for product, quantity in lines.items():
        quota = db.execute("""SELECT q.id,p.price FROM quotas q JOIN products p ON p.id=q.product
            WHERE q.location=? AND q.product=? AND q.state='Activo' AND p.active=1 AND q.remaining>=?""",
                           (location, product, quantity)).fetchone()
        if not quota:
            fail("Cupo local insuficiente o bloqueado.")
        db.execute("UPDATE quotas SET remaining=remaining-? WHERE id=?", (quantity, quota["id"]))
        event_lines.append(dict(product=product, quantity=quantity, price=quota["price"], quota=quota["id"]))
    profile=None
    if order.customer and order.customer >= (1<<51):
        profile=dict(record(db,"SELECT name,phone,email FROM customers WHERE id=?",(order.customer,)))
    event = Event(customer_record=profile,id=order.id, actor=user["name"], lines=event_lines, customer=order.customer, created=now(),tracking=new_tracking())
    create_order(db, identifier, "Caja", location, [(l.product,l.quantity,l.price) for l in event.lines], event.customer,tracking=event.tracking)
    db.execute("INSERT INTO events(id,location,payload,state) VALUES (?,?,?,'Pendiente')",
               (identifier, location, canonical(event.model_dump(mode="json"))))
    audit(db, user["name"], "Venta local", identifier)
    return {**receipt(db,identifier),"state":"Pendiente"}


class BranchSync:
    def __init__(self, path, location, central, key, client=None):
        self.path = path
        self.location = location
        self.url = f"{central}/api/exchange/{location}"
        self.key = key
        self.lock = threading.Lock()
        self.client = client or httpx.Client(timeout=3, trust_env=False)

    def status(self):
        with transaction(self.path) as db:
            settings = dict(db.execute("SELECT key,value FROM settings"))
            pending = db.execute("SELECT COUNT(*) FROM events WHERE state='Pendiente'").fetchone()[0]
            rejected = db.execute("SELECT COUNT(*) FROM events WHERE state='Rechazado'").fetchone()[0]
        return {"connected": settings.get("connected") == "1" and settings.get("cut") != "1",
                "cut": settings.get("cut") == "1", "pending": pending, "rejected": rejected,
                "at": settings.get("last_sync")}

    def run(self):
        with self.lock:
            return self._run()

    def _run(self):
        with transaction(self.path, True) as db:
            settings = dict(db.execute("SELECT key,value FROM settings"))
            if settings.get("cut") == "1":
                return
            events = rows(db, "SELECT payload FROM events WHERE state='Pendiente' ORDER BY rowid LIMIT 100")
            closed = []
            for row in db.execute("SELECT id FROM quotas WHERE state='Bloqueado'"):
                unresolved = db.execute("""SELECT 1 FROM events e, json_each(e.payload,'$.lines') l
                    WHERE e.state!='Sincronizado' AND json_extract(l.value,'$.quota')=? LIMIT 1""",
                                        (row["id"],)).fetchone()
                if not unresolved:
                    closed.append(row["id"])
            pending = db.execute("SELECT COUNT(*) FROM events WHERE state='Pendiente'").fetchone()[0]
        try:
            response = self.client.post(self.url, headers={"Authorization": "Bearer " + self.key},
                                        json=dict(events=[json.loads(e["payload"]) for e in events],
                                                  closed=closed, pending=max(0, pending-len(events))))
            package = response.raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            with transaction(self.path, True) as db:
                db.execute("INSERT OR REPLACE INTO settings VALUES ('connected','0')")
            return
        with transaction(self.path, True) as db:
            if events and settings.get("drop_ack") == "1":
                db.execute("DELETE FROM settings WHERE key='drop_ack'")
                return
            for resource, columns in {
                "products": ("id","sku","name","price","minimum","description","category","brand","unit","active"),
                "customers": ("id","name","contact","identity","phone","email"),
                "users": ("id","name","password","role","location","active")
            }.items():
                values = package["operators" if resource == "users" else resource]
                field_list = ",".join(columns)
                bindings = ",".join(":"+col for col in columns)
                updates = ",".join(f"{col}=excluded.{col}" for col in columns[1:])
                if resource == "customers":
                    db.executemany("""INSERT OR IGNORE INTO customers(id,name,contact,identity,phone,email)
                        VALUES (:id,:name,:contact,:identity,:phone,:email)""",values)
                    db.executemany("""UPDATE customers SET name=:name,contact=:contact,identity=:identity,phone=:phone,email=:email
                        WHERE id=:id AND NOT EXISTS(SELECT 1 FROM settings WHERE key='local-customer:'||:id)""",values)
                else:
                    db.executemany(f"INSERT INTO {resource}({field_list}) VALUES ({bindings}) ON CONFLICT(id) DO UPDATE SET {updates}", values)
            # Never overwrite a local balance using a central snapshot.
            for quota in package["quotas"]:
                db.execute("""INSERT INTO quotas VALUES (:id,:location,:product,:remaining,:state)
                    ON CONFLICT(id) DO UPDATE SET state=excluded.state,
                    remaining=CASE WHEN excluded.state='Cerrado' THEN 0 ELSE quotas.remaining END""", quota)
            for event in package["results"]:
                db.execute("UPDATE events SET state=:state,reason=:reason WHERE id=:id", event)
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)",
                           [("last_sync", package["at"]), ("connected", "1")])
