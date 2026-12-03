import hashlib
import hmac
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8-sig")
ADMIN, MANAGER, OPERATOR = "Administrador", "Gerente", "Secretaria de operaciones"
PASSWORD = "Andina2026!"


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310000)
    return f"{salt}:{digest.hex()}"


def verify(password, stored):
    return hmac.compare_digest(password_hash(password, stored.split(":")[0]), stored)


@contextmanager
def transaction(path, write=False):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def initialize(path, branch=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
    with transaction(path, True) as db:
        from .migrations import migrate
        from .demo import extend_demo
        migrate(db)
        if db.execute("SELECT 1 FROM settings WHERE key='seed'").fetchone():
            if not branch:
                extend_demo(db)
            return
        db.executemany("INSERT INTO locations VALUES (?,?,?)", [
            (1, "Bodega central", 1), (2, "Sucursal Norte", 1),
            (3, "Sucursal Centro", 1), (4, "Sucursal Sur", 0)
        ])
        accounts = [(1, "admin", ADMIN, None), (2, "gerente", MANAGER, None),
                    (3, "norte", OPERATOR, 2), (4, "centro", OPERATOR, 3)]
        db.executemany("INSERT INTO users(id,name,password,role,location) VALUES (?,?,?,?,?)", [
            (i, name, password_hash(PASSWORD), role, location)
            for i, name, role, location in accounts if branch is None or location == branch
        ])
        db.execute("INSERT INTO settings VALUES ('seed','1')")
        if branch:
            return
        from .services import movement, create_order, dispatch, receive_purchase, receive_transfer
        names = ["Arroz 1 kg", "Aceite 1 L", "Azúcar 1 kg", "Avena 500 g", "Leche 1 L",
                 "Fideos 400 g", "Harina 1 kg", "Lote offline"]
        db.executemany("INSERT INTO products(id,sku,name,price,minimum) VALUES (?,?,?,?,?)", [
            (i, f"AND-{i:03}", name, 90 + 35*i, 3) for i, name in enumerate(names, 1)
        ])
        db.executemany("INSERT INTO customers(id,name,contact) VALUES (?,?,?)", [
            (i, name, f"cliente{i}@example.test") for i, name in enumerate(
                ["Ana Ruiz", "Luis Mora", "Eva Cedeño", "Juan Solís", "Diana León"], 1)
        ])
        db.executemany("INSERT INTO suppliers(id,name,contact) VALUES (?,?,?)", [
            (i, name, f"proveedor{i}@example.test") for i, name in enumerate(
                ["Granos del Valle", "Abastos Pichincha", "Lácteos Sierra"], 1)
        ])
        for product in range(1, 9):
            db.execute("INSERT INTO supplier_products(supplier,product) VALUES (?,?)", ((product-1)%3+1, product))
            for location in range(1, 5):
                quantity = (10 if location == 2 else 0) if product == 8 else (0 if product == 7 else 2 if product == 6 else 25)
                movement(db, location, product, quantity, "Saldo inicial", "Sistema")
        for i in range(1, 13):
            code = f"DEMO-{i:02}"
            if i <= 6:
                create_order(db, code, "Caja", 2, [(1, 1, 125)], i if i <= 5 else None)
                movement(db, 2, 1, -1, code, "norte")
            else:
                create_order(db, code, "Web", 1, [(2, 1, 160)], guest="Cliente de ejemplo")
                if i in (9, 10, 11):
                    dispatch(db, code, "Sistema")
                elif i == 12:
                    db.execute("DELETE FROM reservations WHERE order_id=?", (code,))
                    db.execute("UPDATE orders SET state='Cancelado',reason='Falta de stock' WHERE id=?", (code,))
                    from .services import set_fulfillment
                    set_fulfillment(db,code,"Cancelada","Falta de stock")
        for i, state in [(1, "Aprobada"), (2, "Aprobada")]:
            db.execute("INSERT INTO purchases(id,location,supplier,state,created) VALUES (?,?,?,?,CURRENT_TIMESTAMP)", (i, 2, 1, state))
            db.execute("INSERT INTO purchase_lines(purchase,product,quantity) VALUES (?,?,?)", (i, 1, 5))
        receive_purchase(db, 2, "norte")
        for i in (1, 2):
            db.execute("INSERT INTO transfers VALUES (?,1,2,3,2,'En tránsito')", (i,))
            movement(db, 1, 3, -2, f"Transferencia {i}", "norte")
        receive_transfer(db, 1, "norte")
        for product, difference in [(1, 0), (2, 0), (3, 1)]:
            stock = db.execute("SELECT stock FROM inventory WHERE location=2 AND product=?", (product,)).fetchone()[0]
            db.execute("INSERT INTO counts(location,product,recorded,counted,actor) VALUES (2,?,?,?,'norte')",
                       (product, stock, stock+difference))
        db.executemany("INSERT INTO indicators VALUES (?,?,?,?)", [
            (1, "Transacciones diarias", "1.200", "2.400"),
            (2, "Exactitud de inventario", "88 %", "≥ 98 %"),
            (3, "Consolidación de reportes", "48 horas", "≤ 2 horas"),
            (4, "Cancelaciones por falta de stock", "8 %", "≤ 2 %"),
            (5, "Disponibilidad mensual", "97 %", "≥ 99,5 %"),
            (6, "Recuperación crítica", "Sin definir", "RTO ≤ 4 h y RPO ≤ 1 h"),
        ])
        extend_demo(db)
