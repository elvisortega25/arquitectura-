from .operations import purchase_scope, require, scope, text
from .purchasing import Delivery, Purchase, prepare, receive
from .services import audit, fail, receipt, record
from .storage import ADMIN, OPERATOR, rows, transaction

from fastapi import Request
from pydantic import BaseModel, Field
import secrets


class LocalCustomer(BaseModel):
    name: str = Field(min_length=1,max_length=120)
    phone: str = Field(default="",max_length=40)
    email: str = Field(default="",max_length=120)


def install_routes(app,path,current,branch):
    @app.get("/api/receipts/{code}")
    def receipt_detail(request: Request,code: str):
        with transaction(path) as db:
            user=current(request,db)
            order=record(db,"SELECT id,location FROM orders WHERE tracking=? OR id=?",(code,code))
            scope(user,order["location"])
            details=receipt(db,order["id"])
            if branch:
                event=db.execute("SELECT state FROM events WHERE id=?",(order["id"],)).fetchone()
                if event:
                    details["state"]=event[0]
            return details

    if branch:
        @app.post("/api/local-customer")
        def add_local_customer(request: Request,data: LocalCustomer):
            with transaction(path,True) as db:
                user=current(request,db)
                identifier=(1<<51)+secrets.randbits(50)
                db.execute("INSERT INTO customers(id,name,contact,phone,email) VALUES (?,?,?,?,?)",
                           (identifier,text(data.name),data.email,data.phone,data.email))
                db.execute("INSERT INTO settings VALUES (?, '1')",(f"local-customer:{identifier}",))
                audit(db,user["name"],"Ficha de cliente local",identifier)
                return {"id":identifier,"name":data.name}
        return

    @app.post("/api/purchases")
    def new_purchase(request: Request,data: Purchase):
        with transaction(path,True) as db:
            user=current(request,db)
            require(user,OPERATOR)
            purchase_scope(user,data.location)
            return {"id":prepare(db,data,user["name"])}

    @app.get("/api/purchases/{purchase}")
    def purchase_detail(request: Request,purchase: int):
        with transaction(path) as db:
            user=current(request,db)
            order=dict(record(db,"""SELECT c.*,s.name proveedor,l.name destino FROM purchases c
                JOIN suppliers s ON s.id=c.supplier JOIN locations l ON l.id=c.location WHERE c.id=?""",(purchase,)))
            purchase_scope(user,order["location"])
            order["lineas"]=rows(db,"""SELECT p.id producto_id,p.sku,p.name producto,d.unit unidad,d.quantity solicitadas,
                d.received recibidas,d.quantity-d.received pendientes,d.cost costo_centavos,d.discount descuento_centavos,
                d.cost*d.quantity-d.discount subtotal_centavos FROM purchase_lines d JOIN products p ON p.id=d.product
                WHERE d.purchase=?""",(purchase,))
            order["total_centavos"]=sum(line["subtotal_centavos"] for line in order["lineas"])
            order["recepciones"]=rows(db,"""SELECT d.reference referencia,d.received_at fecha,d.actor usuario,
                GROUP_CONCAT(p.name||' × '||l.quantity) productos FROM deliveries d JOIN delivery_lines l ON l.delivery=d.id
                JOIN products p ON p.id=l.product WHERE d.purchase=? GROUP BY d.id ORDER BY d.received_at""",(purchase,))
            return order

    @app.post("/api/purchases/{purchase}/deliveries")
    def delivery(request: Request,purchase: int,data: Delivery):
        with transaction(path,True) as db:
            user=current(request,db)
            require(user,OPERATOR)
            purchase_scope(user,record(db,"SELECT location FROM purchases WHERE id=?",(purchase,))[0])
            return receive(db,purchase,data,user["name"])

    @app.get("/api/suppliers/{supplier}")
    def supplier_detail(request: Request,supplier: int):
        with transaction(path) as db:
            user=current(request,db)
            location=user["location"] if user["role"]==OPERATOR else None
            info=dict(record(db,"SELECT * FROM suppliers WHERE id=?",(supplier,)))
            info["productos"]=rows(db,"""SELECT p.id,p.name,p.sku,p.unit,sp.reference referencia,sp.cost
                FROM supplier_products sp JOIN products p ON p.id=sp.product WHERE sp.supplier=? ORDER BY p.name""",(supplier,))
            info["compras"]=rows(db,"""SELECT c.id,c.state estado,c.expected prevista,l.name destino,
                SUM(d.quantity-d.received) pendientes,SUM(d.quantity*d.cost-d.discount) total_centavos
                FROM purchases c JOIN purchase_lines d ON d.purchase=c.id JOIN locations l ON l.id=c.location
                WHERE c.supplier=? AND (? IS NULL OR c.location IN (1,?)) GROUP BY c.id ORDER BY c.id DESC""",(supplier,location,location))
            return info

    @app.get("/api/customers/{customer}")
    def customer_detail(request: Request,customer: int):
        with transaction(path) as db:
            user=current(request,db)
            require(user,OPERATOR)
            location=user["location"]
            info=dict(record(db,"SELECT * FROM customers WHERE id=?",(customer,)))
            info["direcciones"]=rows(db,"SELECT address direccion FROM customer_addresses WHERE customer=?",(customer,))
            info["notas"]=rows(db,"SELECT note observacion,actor usuario,created fecha FROM customer_notes WHERE customer=? ORDER BY id DESC",(customer,))
            info["ventas"]=rows(db,"""SELECT o.tracking codigo,o.fulfillment estado,o.created fecha,o.channel canal,
              SUM(l.quantity*l.price) total_centavos FROM orders o JOIN order_lines l ON l.order_id=o.id
              WHERE o.customer=? AND o.location=? GROUP BY o.id ORDER BY o.created DESC""",(customer,location))
            confirmed=[row for row in info["ventas"] if row["estado"]!="Cancelada"]
            info["resumen"]={"compras":len(confirmed),"total_centavos":sum(row["total_centavos"] for row in confirmed),
                             "ultima":confirmed[0]["fecha"] if confirmed else None}
            return info

    @app.get("/api/products/{product}/history")
    def product_history(request: Request,product: int):
        with transaction(path) as db:
            user=current(request,db)
            location=user["location"] if user["role"]==OPERATOR else None
            return rows(db,"""SELECT m.created fecha,m.delta cantidad,l.name ubicacion,m.actor usuario,m.origin origen,
                o.tracking codigo FROM movements m JOIN locations l ON l.id=m.location LEFT JOIN orders o ON o.id=m.origin
                WHERE m.product=? AND (? IS NULL OR m.location=?) ORDER BY m.id DESC""",(product,location,location))
