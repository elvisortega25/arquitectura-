from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from .purchasing import Delivery, receive
from .services import available, create_order, dispatch, movement, receive_transfer, set_fulfillment

CATALOG = {
    "Despensa": ("Atún 170 g","Lenteja 500 g","Fréjol rojo 500 g","Maíz dulce 300 g","Salsa de tomate 200 g","Sal 1 kg"),
    "Bebidas": ("Agua 600 ml","Jugo naranja 1 L","Té frío 500 ml","Café molido 200 g","Chocolate en polvo 250 g","Cola 1,5 L"),
    "Lácteos": ("Yogur natural 1 L","Queso fresco 400 g","Leche en polvo 400 g","Mantequilla 200 g","Crema de leche 200 ml"),
    "Limpieza": ("Lavavajillas 500 ml","Detergente 1 kg","Cloro 1 L","Limpiapisos 1 L","Esponjas x3"),
    "Higiene": ("Jabón de manos 250 ml","Pasta dental 90 g","Champú 400 ml","Papel higiénico x4","Toallas húmedas x50"),
    "Snacks": ("Galletas de avena 150 g","Chifles 100 g","Maní 150 g","Granola 300 g","Barras de cereal x6"),
}


def extend_demo(db):
    if db.execute("SELECT 1 FROM settings WHERE key='seed_operacion'").fetchone():
        return
    for number, name in enumerate(("Consumo Pacífico","Distribuidora Palma","Limpieza Sierra","Abarrotes del Puerto","Bebidas del Valle"),4):
        db.execute("""INSERT INTO suppliers(name,contact,tax_id,phone,email,address,lead_days,terms)
            VALUES (?,?,?,?,?,?,?,?)""",
            (name,f"Ventas {name}",f"FICT-{number:06}",f"02-555-01{number:02}",f"proveedor{number}@example.test",
             f"Avenida Inventada {number*10}",number%4+1,"Crédito a 30 días"))
    for number in range(1,4):
        db.execute("""UPDATE suppliers SET tax_id=?,phone=?,email=contact,address=?,lead_days=?,terms=? WHERE id=? AND tax_id=''""",
                   (f"FICT-{number:06}",f"02-555-01{number:02}",f"Calle Demo {number}",number,"Crédito a 15 días",number))
    supplier_ids = [row[0] for row in db.execute("SELECT id FROM suppliers WHERE tax_id LIKE 'FICT-%' ORDER BY id")]
    products = []
    number = 9
    for category,names in CATALOG.items():
        for name in names:
            sku = f"DEMO-AND-{number:03}"
            price = 105 + (number*23)%475
            minimum = 4+number%5
            product = db.execute("""INSERT INTO products(sku,name,price,minimum,description,category,brand)
                VALUES (?,?,?,?,?,?,?)""",(sku,name,price,minimum,f"Presentación comercial de {name}",category,"Andina Selección")).lastrowid
            products.append(product)
            for location in (1,2,3,4):
                units = 3 if number == 9 and location == 2 else 45+((number+location)*7)%46
                movement(db,location,product,units,"Saldo demo de ampliación","Sistema")
            supplier = supplier_ids[(number-9)%len(supplier_ids)]
            db.execute("INSERT INTO supplier_products VALUES (?,?,?,?)",(supplier,product,f"REF-{number:03}",price*7//10))
            number += 1
    db.execute("""UPDATE supplier_products SET reference='REF-'||product,
        cost=(SELECT price*7/10 FROM products WHERE id=product) WHERE reference='' AND product<=8 AND supplier<=3""")
    db.execute("UPDATE products SET category='Lácteos' WHERE id=5 AND sku='AND-005'")
    clients = []
    surnames = ("Vega","Ríos","Arias","Méndez","Zambrano")
    names = ("Sofía","Mateo","Valeria","Emilio","Isabel")
    for index in range(25):
        number = index+6
        client = db.execute("""INSERT INTO customers(name,contact,identity,phone,email) VALUES (?,?,?,?,?)""",
            (f"{names[index//5]} {surnames[index%5]}",f"cliente{number}@example.test",
             f"CLI-DEMO-{number:03}",f"099-555-{number:04}",f"cliente{number}@example.test")).lastrowid
        clients.append(client)
        db.execute("INSERT INTO customer_addresses(customer,address) VALUES (?,?)",
                   (client,f"Calle de Demostración {number*7}, Ecuador"))
    today = datetime.now(timezone.utc)
    for index in range(38):
        # Only new products participate. The last lot is untouched.
        product = products[1+index%(len(products)-1)]
        location = 1+index%3 if index%3 else 2+index%3
        code = f"AND-OP-{index+1:03}"
        channel = "Caja" if index%3==0 else "Web"
        mode = "Retiro" if index%2 else "Domicilio"
        when = (today-timedelta(days=index%7,hours=index%8)).strftime("%Y-%m-%d %H:%M:%S")
        price = db.execute("SELECT price FROM products WHERE id=?",(product,)).fetchone()[0]
        create_order(db,code,channel,location,[(product,1+index%3,price)],clients[index%25],
                     mode=mode if channel=="Web" else "Inmediata")
        if channel == "Caja":
            movement(db,location,product,-1,code,"Sistema")
        elif index%5 == 0:
            db.execute("DELETE FROM reservations WHERE order_id=?",(code,))
            db.execute("UPDATE orders SET state='Cancelado' WHERE id=?",(code,))
            set_fulfillment(db,code,"Cancelada","Solicitud del cliente")
        elif index%5 in (1,2,3):
            set_fulfillment(db,code,"En preparación")
            if index%5==1:
                dispatch(db,code,"Sistema")
            elif index%5==2 and mode=="Retiro":
                set_fulfillment(db,code,"Lista para retiro")
        db.execute("UPDATE orders SET created=? WHERE id=?",(when,code))
        db.execute("UPDATE order_history SET created=? WHERE order_id=?",(when,code))
        db.execute("UPDATE movements SET created=? WHERE origin=?",(when,code))
    states = ("Borrador","Pendiente de aprobación","Aprobada","Recibida parcialmente","Recibida")
    for index in range(10):
        product = products[index]
        supplier,cost = db.execute("SELECT supplier,cost FROM supplier_products WHERE product=?",(product,)).fetchone()
        state = states[index%len(states)]
        purchase = db.execute("""INSERT INTO purchases(location,supplier,state,expected,created) VALUES (?,?,?,?,?)""",
             (1+index%4,supplier,state if index%5<3 else "Aprobada",
              (today+timedelta(days=index+1)).date().isoformat(),
              (today-timedelta(days=index)).strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
        db.execute("INSERT INTO purchase_lines(purchase,product,quantity,cost) VALUES (?,?,?,?)",(purchase,product,20,cost))
        if index%5>=3:
            receive(db,purchase,Delivery(id=uuid5(NAMESPACE_URL,f"andina-demo-entrega-{index}"),
                reference=f"ENT-DEMO-{index:02}",lines=[{"product":product,"quantity":8 if index%5==3 else 20}]),"Sistema")
    for index in range(4):
        product = products[index+12]
        transfer = db.execute("INSERT INTO transfers(source,target,product,quantity,state) VALUES (1,?,?,4,'En tránsito')",
                              (2+index%3,product)).lastrowid
        movement(db,1,product,-4,f"Transferencia {transfer}","Sistema")
        if index%2==0:
            receive_transfer(db,transfer,"Sistema")
    for index in range(9):
        product = products[index]
        location = 2+index%3
        stock = available(db,location,product)[0]
        db.execute("""INSERT INTO counts(location,product,recorded,counted,actor,created) VALUES (?,?,?,?,?,?)""",
                   (location,product,stock,stock-(index%4==0),"Sistema",
                    (today-timedelta(days=1+index%5)).strftime("%Y-%m-%d %H:%M:%S")))
    db.execute("INSERT INTO settings VALUES ('seed_operacion','1')")
