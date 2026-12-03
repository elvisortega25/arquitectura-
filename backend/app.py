import csv
import io
import json
import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from threading import Event as StopEvent, Thread

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from .directories import install_routes
from .operations import Action, operate, require, reserve, scope
from .services import Order, audit, available, create_order, fail, movement, priced_lines, receipt, record
from .storage import ADMIN, MANAGER, OPERATOR, ROOT, initialize, rows, transaction, verify
from .sync import Batch, BranchSync, exchange_batch, local_sale

SESSION = "andina_sesion"
DEMO_KEY = "andina-norte-demo-2026"


class Login(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=128)


def inventory(db, location=None):
    result = rows(db, """SELECT l.id ubicacion_id,p.id producto_id,l.name ubicacion,p.name producto,p.sku,p.category categoria,p.unit unidad,p.minimum minimo,p.active activo
              FROM locations l CROSS JOIN products p WHERE (? IS NULL OR l.id=?) ORDER BY l.id,p.id""",
                  (location, location))
    for item in result:
        item.update(zip(("fisico","reservado","cupo","disponible"),
                        available(db,item["ubicacion_id"],item["producto_id"])))
        item["transito"]=db.execute("""SELECT COALESCE(SUM(quantity),0) FROM transfers
            WHERE target=? AND product=? AND state='En tránsito'""",(item["ubicacion_id"],item["producto_id"])).fetchone()[0]
        item["situacion"]="Agotado" if item["disponible"]==0 else "Disponible"
        item["en_bodega"]=available(db,1,item["producto_id"])[3]
        supplier=db.execute("""SELECT sp.supplier FROM supplier_products sp JOIN suppliers s ON s.id=sp.supplier
            WHERE sp.product=? AND s.active=1 ORDER BY sp.cost,sp.supplier LIMIT 1""",(item["producto_id"],)).fetchone()
        item["proveedor_sugerido"]=supplier[0] if supplier else None
        item["alerta"] = "Stock bajo" if item["disponible"] < item["minimo"] else ""
    return result


def order_list(db, location=None, customer=None, channel=None):
    return rows(db, """SELECT o.tracking codigo,o.created fecha,o.channel canal,l.name ubicacion,o.mode modalidad,
        COALESCE(c.name,NULLIF(o.guest,''),'Consumidor final') cliente,o.fulfillment estado,o.reason motivo,
        SUM(d.quantity*d.price) total_centavos,GROUP_CONCAT(p.name||' × '||d.quantity,', ') productos
        FROM orders o JOIN locations l ON l.id=o.location LEFT JOIN customers c ON c.id=o.customer
        JOIN order_lines d ON d.order_id=o.id JOIN products p ON p.id=d.product
        WHERE (? IS NULL OR o.location=?) AND (? IS NULL OR o.customer=?) AND (? IS NULL OR o.channel=?)
        GROUP BY o.id ORDER BY o.created DESC,o.id""", (location,location,customer,customer,channel,channel))


def recovery(db, start, end):
    item = db.execute("""SELECT result FROM evidence WHERE kind='Recuperación'
        AND date(created) BETWEEN ? AND ? ORDER BY id DESC LIMIT 1""",(str(start),str(end))).fetchone()
    return item[0] if item else "Sin medición"


def consolidation(db, end, expected):
    closure = datetime.combine(end + timedelta(days=1), day_time.min, timezone.utc)
    if closure > datetime.now(timezone.utc):
        return "Sin medición"
    if not expected:
        return "0 h (datos centrales)"
    available_at = closure
    for branch in expected:
        receipt = db.execute("""SELECT MIN(arrived) FROM sync_receipts
            WHERE location=? AND arrived>=? AND pending=0""",
                             (branch,closure.strftime("%Y-%m-%d %H:%M:%S"))).fetchone()[0]
        if not receipt:
            return "Sin medición"
        available_at = max(available_at,datetime.fromisoformat(receipt).replace(tzinfo=timezone.utc))
    elapsed = (available_at-closure).total_seconds()/3600
    return f"{elapsed:.2f} h"


def report(db, start, end, location, expected, channel=None):
    args = (str(start),str(end))
    site = (location,location)
    trades = db.execute("""SELECT COUNT(*) FROM orders WHERE date(created) BETWEEN ? AND ?
        AND state IN ('Confirmado','Despachado') AND (? IS NULL OR location=?) AND (? IS NULL OR channel=?)""",
                      (*args,*site,channel,channel)).fetchone()[0]
    correct, count = db.execute("""SELECT SUM(recorded=counted),COUNT(*) FROM counts
        WHERE date(created) BETWEEN ? AND ? AND (? IS NULL OR location=?)""", (*args,*site)).fetchone()
    canceled, web = db.execute("""SELECT SUM(state='Cancelado' AND lower(reason)='falta de stock'),COUNT(*)
        FROM orders WHERE channel='Web' AND date(created) BETWEEN ? AND ? AND (? IS NULL OR location=?)""", (*args,*site)).fetchone()
    measured = [
        (f"{trades} confirmadas", "Pedidos en estado Confirmado o Despachado"),
        (f"{correct/count:.1%}" if count else "Sin medición", "Líneas de conteo físico"),
        (consolidation(db,end,expected), "Cierre UTC y confirmaciones de sincronización sin pendientes"),
        (f"{canceled/web:.1%}" if web else "Sin medición", "Pedidos de la tienda virtual"),
        ("Sin medición", "Monitoreo mensual"),
        (recovery(db, start, end), "Pruebas de respaldo y restauración"),
    ]
    evidence = rows(db,"SELECT * FROM evidence ORDER BY id DESC")
    indicators = rows(db,"SELECT name indicador,baseline inicial,target meta FROM indicators ORDER BY id")
    for item,(value,source) in zip(indicators,measured):
        item.update(medido=value,periodo=f"{start} a {end}",fuente=source)
    return {"Indicadores": indicators,
            "Ventas por canal": rows(db,"""SELECT o.channel canal,COUNT(*) operaciones,SUM(t.total) total_centavos
                FROM orders o JOIN (SELECT order_id,SUM(quantity*price) total FROM order_lines GROUP BY order_id) t
                ON t.order_id=o.id WHERE date(o.created) BETWEEN ? AND ? AND (? IS NULL OR o.location=?)
                AND (? IS NULL OR o.channel=?) AND o.state IN ('Confirmado','Despachado') GROUP BY o.channel""",
                (*args,*site,channel,channel)),
            "Pedidos por estado": rows(db,"""SELECT fulfillment estado,COUNT(*) operaciones FROM orders
                WHERE date(created) BETWEEN ? AND ? AND (? IS NULL OR location=?) AND (? IS NULL OR channel=?)
                GROUP BY fulfillment""",(*args,*site,channel,channel)),
            "Compras pendientes":rows(db,"""SELECT id,state estado,expected prevista FROM purchases
                WHERE state IN ('Pendiente de aprobación','Aprobada','Recibida parcialmente')
                AND (? IS NULL OR location=?) ORDER BY id DESC""",site),
            "Stock bajo": [i for i in inventory(db,location) if i["alerta"]],
            "Última sincronización y pendientes informados": rows(db, """SELECT l.name sucursal,
                COALESCE(s.last_sync,'Sin sincronización') ultima,s.pending pendientes
                FROM locations l LEFT JOIN sync_state s ON s.location=l.id WHERE l.id<>1"""),
            "Incidencias": rows(db,"SELECT id,location ubicacion,event evento,reason motivo,state estado,created fecha FROM incidents ORDER BY id DESC"),
            "Evidencias": evidence}


def create_app(path=None, branch=None, central=None, keys=None, transport=None, auto_sync=True):
    path = Path(path or ROOT / "database" / (f"sucursal-{branch}.sqlite3" if branch else "central.sqlite3"))
    keys = keys or {"2": DEMO_KEY}
    sync = BranchSync(path,branch,central or "http://127.0.0.1:8000",keys[str(branch)],transport) if branch else None
    cookie = f"{SESSION}_{branch}" if branch else SESSION
    templates = Jinja2Templates(directory=ROOT / "frontend")

    @asynccontextmanager
    async def lifespan(_app):
        initialize(path,branch)
        stop = StopEvent()
        worker = None
        if sync and auto_sync:
            def loop():
                while not stop.is_set():
                    sync.run()
                    stop.wait(3)
            worker = Thread(target=loop,daemon=True)
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if worker:
                worker.join(timeout=5)

    app = FastAPI(title="Comercial Andina",lifespan=lifespan)
    app.state.path = path
    app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")

    def current(request, db):
        token = request.cookies.get(cookie,"")
        user = db.execute("""SELECT u.id,u.name,u.role,u.location FROM users u
            JOIN sessions s ON s.user=u.id WHERE s.token=? AND s.expires>? AND u.active=1""",
                          (token,int(time.time()))).fetchone()
        if user is None:
            fail("Inicia sesión.",401)
        return dict(user)

    @app.exception_handler(sqlite3.IntegrityError)
    def integrity(_request, _error):
        return JSONResponse({"detail":"El registro ya existe o tiene referencias inválidas."},409)

    @app.get("/")
    def index(request: Request):
        return templates.TemplateResponse(request=request,name="index.html",context={"branch":branch})

    @app.post("/api/login")
    def login(body: Login):
        with transaction(path,True) as db:
            user = db.execute("SELECT * FROM users WHERE name=? AND active=1",(body.name,)).fetchone()
            if not user or not verify(body.password,user["password"]):
                fail("Credenciales incorrectas.",401)
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
            db.execute("INSERT INTO sessions VALUES (?,?,?)",(token,user["id"],int(time.time())+28800))
            audit(db,user["name"],"Inicio de sesión","")
            response = JSONResponse({"name":user["name"],"role":user["role"],"location":user["location"]})
            response.set_cookie(cookie,token,max_age=28800,httponly=True,samesite="strict")
            return response

    @app.post("/api/logout")
    def logout(request: Request):
        with transaction(path,True) as db:
            user = current(request,db)
            db.execute("DELETE FROM sessions WHERE token=?",(request.cookies[cookie],))
            audit(db,user["name"],"Cierre de sesión","")
        response = JSONResponse({"ok":True})
        response.delete_cookie(cookie)
        return response

    @app.get("/api/me")
    def me(request: Request):
        with transaction(path) as db:
            return current(request,db)

    @app.get("/api/options")
    def options(request: Request):
        with transaction(path) as db:
            user = current(request,db)
            return {"products":rows(db,"SELECT * FROM products ORDER BY name"),
                    "locations":rows(db,"SELECT id,name FROM locations ORDER BY id"),
                    "customers":rows(db,"SELECT * FROM customers ORDER BY name"),
                    "suppliers":rows(db,"SELECT * FROM suppliers ORDER BY name"),
                    "user":user}

    install_routes(app,path,current,branch)

    if branch:
        @app.get("/api/branch")
        def branch_view(request: Request):
            with transaction(path) as db:
                current(request,db)
                return {"sync":sync.status(),
                        "Cupos locales":rows(db,"""SELECT p.sku,p.name producto,q.remaining saldo,q.state estado
                           FROM quotas q JOIN products p ON p.id=q.product WHERE q.state!='Cerrado' ORDER BY p.name"""),
                        "Historial de caja":order_list(db,branch),
                        "Cola de sincronización":rows(db,"SELECT id codigo,state estado,reason motivo,created fecha FROM events ORDER BY rowid DESC")}

        @app.post("/api/sale")
        def sale(request: Request, order: Order):
            with transaction(path,True) as db:
                return local_sale(db,order,current(request,db),branch)

        @app.post("/api/branch/{action}")
        def branch_control(action: str,request: Request):
            with sync.lock:
                with transaction(path,True) as db:
                    user = current(request,db)
                    if action in ("corte","reconectar","perder-confirmacion"):
                        key = "drop_ack" if action == "perder-confirmacion" else "cut"
                        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",(key,"0" if action=="reconectar" else "1"))
                        audit(db,user["name"],action,"Demostración")
                    elif action != "sincronizar":
                        fail("Acción desconocida.",404)
            if action != "corte":
                sync.run()
            return sync.status()
        return app


    @app.post("/api/sale")
    def central_sale(request: Request, order: Order):
        with transaction(path,True) as db:
            user = current(request,db)
            require(user,OPERATOR)
            scope(user,order.location)
            if str(order.location) in keys:
                fail("Esta sucursal registra ventas en su caja local.")
            code = str(order.id)
            lines = priced_lines(db,order.lines)
            existing = db.execute("SELECT * FROM orders WHERE id=?", (code,)).fetchone()
            if existing:
                old_lines = rows(db,"SELECT product,quantity FROM order_lines WHERE order_id=?",(code,))
                if (existing["channel"],existing["location"],existing["customer"]) != ("Caja",order.location,order.customer) or {
                    r["product"]: r["quantity"] for r in old_lines
                } != {p:q for p,q,_ in lines}:
                    fail("La referencia pertenece a otra venta.")
                return {**receipt(db,code),"state":"Confirmado"}
            for product,quantity,_ in lines:
                if not record(db,"SELECT active FROM products WHERE id=?",(product,))[0]:
                    fail("Un producto está inactivo.")
                if available(db,order.location,product)[3] < quantity:
                    fail("Stock insuficiente.")
            create_order(db,code,"Caja",order.location,lines,order.customer)
            for product,quantity,_ in lines:
                movement(db,order.location,product,-quantity,code,user["name"])
            audit(db,user["name"],"Venta de caja",code)
            return {**receipt(db,code),"state":"Confirmado"}

    @app.post("/api/exchange/{location}")
    def exchange(location: int,batch: Batch,authorization: str = Header(default="")):
        return exchange_batch(path,keys,location,batch,authorization)

    @app.get("/api/shop")
    def shop():
        with transaction(path) as db:
            locations = rows(db,"SELECT id,name FROM locations WHERE web=1")
            products = rows(db,"SELECT * FROM products WHERE active=1 ORDER BY id")
            for product in products:
                product["availability"] = {l["id"]:available(db,l["id"],product["id"])[3] for l in locations}
            return {"products":products,"locations":locations}

    @app.post("/api/shop")
    def checkout(order: Order):
        with transaction(path,True) as db:
            code = reserve(db,order)
            return receipt(db,code)

    @app.get("/api/track/{code}")
    def track(code: str):
        with transaction(path) as db:
            item = dict(record(db,"""SELECT id,tracking codigo,fulfillment estado,mode modalidad,
                reason motivo,created fecha FROM orders WHERE tracking=? OR id=?""",(code,code)))
            item["historial"]=rows(db,"SELECT state estado,reason motivo,created fecha FROM order_history WHERE order_id=? ORDER BY id",
                                   (item.pop("id"),))
            return item

    @app.post("/api/action/{operation}")
    def action(request: Request,operation: str,body: Action):
        with transaction(path,True) as db:
            return operate(db,current(request,db),operation,body)

    @app.get("/api/view/{page}")
    def view(request: Request,page: str,start: date | None=None,end: date | None=None,customer: int | None=None,
             site: int | None=None,channel: str | None=None):
        with transaction(path) as db:
            user = current(request,db)
            location = user["location"] if user["role"] == OPERATOR else None
            if page == "panel":
                require(user,MANAGER)
                first,last = start or date.today(),end or date.today()
                if first > last or last == date.max:
                    fail("El período debe finalizar después de su inicio.",422)
                return report(db,first,last,site,keys,channel)
            if page == "inventario":
                return {"Existencias":inventory(db,location),
                        "Movimientos":rows(db,"""SELECT m.id,l.name ubicacion,p.name producto,m.delta cantidad,
                        m.origin origen,m.actor usuario,m.created fecha FROM movements m JOIN products p ON p.id=m.product
                        JOIN locations l ON l.id=m.location WHERE (? IS NULL OR m.location=?)
                        ORDER BY m.id DESC LIMIT 100""",(location,location)),
                         "Conteos físicos":rows(db,"""SELECT c.id,l.name ubicacion,p.name producto,c.recorded registrado,c.counted conteo,
                        c.actor usuario,c.created fecha FROM counts c JOIN locations l ON l.id=c.location
                        JOIN products p ON p.id=c.product WHERE (? IS NULL OR c.location=?)
                        AND (? IS NULL OR date(c.created)>=?) AND (? IS NULL OR date(c.created)<=?)
                        ORDER BY c.id DESC""",(location or site,location or site,str(start) if start else None,str(start) if start else None,str(end) if end else None,str(end) if end else None))}
            if page == "ventas":
                return {"Operaciones":[row for row in order_list(db,location or site,customer,channel)
                    if (not start or row["fecha"][:10]>=str(start)) and (not end or row["fecha"][:10]<=str(end))]}
            if page == "clientes":
                require(user,OPERATOR)
                return {"Clientes":rows(db,"SELECT id,name nombre,identity identificacion,phone telefono,email correo FROM customers ORDER BY name"),
                        "Historial del cliente":order_list(db,location,customer) if customer else []}
            if page == "compras":
                return {"Órdenes de compra":rows(db,"""SELECT c.id,l.name ubicacion,s.name proveedor,c.state estado,c.expected prevista, SUM(d.quantity-d.received) pendientes, SUM(d.cost*d.quantity-d.discount) total_centavos,
                    GROUP_CONCAT(p.name||' × '||d.quantity) productos FROM purchases c JOIN locations l ON l.id=c.location
                    JOIN suppliers s ON s.id=c.supplier JOIN purchase_lines d ON d.purchase=c.id
                    JOIN products p ON p.id=d.product WHERE (? IS NULL OR c.location IN (1,?)) GROUP BY c.id ORDER BY c.id DESC""",(location,location)),
                    "Transferencias":rows(db,"""SELECT t.id,a.name origen,b.name destino,p.name producto,t.quantity cantidad,t.state estado
                      FROM transfers t JOIN locations a ON a.id=t.source JOIN locations b ON b.id=t.target JOIN products p ON p.id=t.product
                      WHERE (? IS NULL OR t.target=?) ORDER BY t.id DESC""",(location,location)),
                    "Proveedores":rows(db,"""SELECT s.id,s.name nombre,s.tax_id identificacion,s.contact contacto,s.phone telefono,s.email correo,s.active activo,GROUP_CONCAT(p.name) productos
                       FROM suppliers s LEFT JOIN supplier_products sp ON sp.supplier=s.id LEFT JOIN products p ON p.id=sp.product
                       GROUP BY s.id ORDER BY s.name"""),
                    "Alertas de stock": [i for i in inventory(db,location) if i["alerta"]]}
            if page == "administracion":
                require(user,ADMIN)
                return {"Cuentas":rows(db,"SELECT id,name usuario,role rol,location ubicacion,active activo FROM users"),
                        "Catálogo":rows(db,"SELECT id,sku,name nombre,price precio_centavos,minimum minimo FROM products"),
                        "Cupos":rows(db,"""SELECT q.id codigo,l.name ubicacion,p.name producto,q.remaining saldo,q.state estado
                           FROM quotas q JOIN locations l ON l.id=q.location JOIN products p ON p.id=q.product ORDER BY q.rowid DESC"""),
                        "Auditoría":rows(db,"SELECT actor usuario,operation operacion,details detalle,created fecha FROM audit ORDER BY id DESC LIMIT 100")}
            if page == "incidencias":
                require(user,MANAGER)
                return {"Incidencias":rows(db,"SELECT id,location ubicacion,event evento,payload datos,reason motivo,state estado,created fecha FROM incidents ORDER BY id DESC")}
            fail("Pantalla desconocida.",404)

    @app.get("/api/contabilidad.csv")
    def accounting(request: Request):
        with transaction(path) as db:
            require(current(request,db),MANAGER,ADMIN)
            output = io.StringIO()
            columns = ["codigo","fecha","canal","ubicacion","cliente","estado","total_centavos","productos"]
            writer = csv.DictWriter(output,columns,extrasaction="ignore")
            writer.writeheader()
            for item in order_list(db):
                if item["estado"] in ("Entregada","Despachada"):
                    writer.writerow({k: ("'" + v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v) for k,v in item.items()})
            return Response(output.getvalue(),media_type="text/csv",
                            headers={"Content-Disposition":"attachment; filename=ventas-andina.csv"})
    return app


def configured_app():
    branch = int(os.environ["ANDINA_BRANCH"]) if os.getenv("ANDINA_BRANCH") else None
    keys = json.loads(os.getenv("ANDINA_SYNC_KEYS",json.dumps({"2":DEMO_KEY})))
    return create_app(os.getenv("ANDINA_DB"),branch,os.getenv("ANDINA_CENTRAL"),keys)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(configured_app(),host="127.0.0.1",port=int(os.getenv("ANDINA_PORT","8000")))
