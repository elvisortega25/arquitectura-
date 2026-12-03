from .storage import rows

COLUMNS = {
    "products": {
        "description": "TEXT NOT NULL DEFAULT ''", "category": "TEXT NOT NULL DEFAULT 'Despensa'",
        "brand": "TEXT NOT NULL DEFAULT 'Andina'", "unit": "TEXT NOT NULL DEFAULT 'unidad'",
        "active": "INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))",
    },
    "suppliers": {
        "tax_id": "TEXT NOT NULL DEFAULT ''", "phone": "TEXT NOT NULL DEFAULT ''",
        "email": "TEXT NOT NULL DEFAULT ''", "address": "TEXT NOT NULL DEFAULT ''",
        "lead_days": "INTEGER NOT NULL DEFAULT 0 CHECK(lead_days>=0)",
        "terms": "TEXT NOT NULL DEFAULT ''", "active": "INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))",
    },
    "supplier_products": {"reference": "TEXT NOT NULL DEFAULT ''", "cost": "INTEGER NOT NULL DEFAULT 0 CHECK(cost>=0)"},
    "customers": {
        "identity": "TEXT NOT NULL DEFAULT ''", "phone": "TEXT NOT NULL DEFAULT ''",
        "email": "TEXT NOT NULL DEFAULT ''",
    },
    "purchases": {"expected": "TEXT NOT NULL DEFAULT ''", "reason": "TEXT NOT NULL DEFAULT ''", "created": "TEXT NOT NULL DEFAULT ''"},
    "purchase_lines": {
        "unit": "TEXT NOT NULL DEFAULT 'unidad'", "cost": "INTEGER NOT NULL DEFAULT 0 CHECK(cost>=0)",
        "discount": "INTEGER NOT NULL DEFAULT 0 CHECK(discount>=0)", "received": "INTEGER NOT NULL DEFAULT 0 CHECK(received>=0)",
    },
    "orders": {
        "tracking": "TEXT", "mode": "TEXT NOT NULL DEFAULT ''", "fulfillment": "TEXT NOT NULL DEFAULT ''",
        "contact": "TEXT NOT NULL DEFAULT ''", "address": "TEXT NOT NULL DEFAULT ''",
    },
}

TABLES = [
    """CREATE TABLE IF NOT EXISTS deliveries(
        id TEXT PRIMARY KEY, purchase INTEGER NOT NULL REFERENCES purchases(id),
        reference TEXT NOT NULL, received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, actor TEXT NOT NULL, fingerprint TEXT NOT NULL,
        resulting_state TEXT NOT NULL, UNIQUE(purchase, reference))""",
    """CREATE TABLE IF NOT EXISTS delivery_lines(
        delivery TEXT REFERENCES deliveries(id), product INTEGER REFERENCES products(id),
        quantity INTEGER NOT NULL CHECK(quantity>0), PRIMARY KEY(delivery,product))""",
    """CREATE TABLE IF NOT EXISTS order_history(
        id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), state TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS customer_addresses(
        id INTEGER PRIMARY KEY, customer INTEGER NOT NULL REFERENCES customers(id), address TEXT NOT NULL,
        UNIQUE(customer,address))""",
    """CREATE TABLE IF NOT EXISTS customer_notes(
        id INTEGER PRIMARY KEY, customer INTEGER NOT NULL REFERENCES customers(id), note TEXT NOT NULL,
        actor TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
]


def migrate(db):
    for table, columns in COLUMNS.items():
        existing = {row["name"] for row in rows(db, f"PRAGMA table_info({table})")}
        for column, definition in columns.items():
            if column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    for sql in TABLES:
        db.execute(sql)
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS order_tracking ON orders(tracking)")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS supplier_tax ON suppliers(tax_id) WHERE tax_id!=''")
    if db.execute("SELECT 1 FROM settings WHERE key='migration_operacion'").fetchone():
        tracking_rules(db)
        return
    # Preserve the original public order ID as an accepted alias after the migration.
    db.execute("""UPDATE orders SET tracking=id, mode=CASE WHEN channel='Caja' THEN 'Inmediata' ELSE 'Domicilio' END,
        fulfillment=CASE state WHEN 'Confirmado' THEN 'Entregada' WHEN 'Reservado' THEN 'Confirmada'
        WHEN 'Despachado' THEN 'Despachada' WHEN 'Cancelado' THEN 'Cancelada' ELSE state END
        WHERE tracking IS NULL""")
    db.execute("""INSERT INTO order_history(order_id,state,reason,created)
        SELECT id,fulfillment,reason,created FROM orders
        WHERE NOT EXISTS(SELECT 1 FROM order_history h WHERE h.order_id=orders.id)""")
    db.execute("""UPDATE purchases SET created=COALESCE((SELECT MIN(m.created) FROM movements m
        WHERE m.origin='Compra '||purchases.id),CURRENT_TIMESTAMP) WHERE created=''""")
    db.execute("""UPDATE purchase_lines SET received=quantity WHERE purchase IN
        (SELECT id FROM purchases WHERE state='Recibida')""")
    db.execute("UPDATE purchases SET state='Pendiente de aprobación' WHERE state='Preparada'")
    db.execute("""INSERT INTO customer_addresses(customer,address)
        SELECT DISTINCT customer, address FROM orders WHERE customer IS NOT NULL AND address!=''""")
    db.execute("INSERT INTO settings VALUES ('migration_operacion','1')")
    tracking_rules(db)


def tracking_rules(db):
    db.execute("""CREATE TRIGGER IF NOT EXISTS tracking_required BEFORE INSERT ON orders
        WHEN NEW.tracking IS NULL OR NEW.tracking='' BEGIN
          SELECT RAISE(ABORT,'Código de seguimiento requerido');
        END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS tracking_permanent BEFORE UPDATE OF tracking ON orders
        WHEN OLD.tracking IS NOT NEW.tracking BEGIN
          SELECT RAISE(ABORT,'Código de seguimiento permanente');
        END""")
