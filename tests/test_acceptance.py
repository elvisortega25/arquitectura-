from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app import DEMO_KEY, create_app
from backend.backup import copy_database
from backend.storage import PASSWORD, initialize, transaction


def login(client, name):
    result = client.post("/api/login",json={"name":name,"password":PASSWORD})
    assert result.status_code == 200, result.text
    return result.json()


def action(client, op, **data):
    return client.post("/api/action/" + op,json=data)


def payload(product=8, quantity=1, location=2, **other):
    return {"id":str(uuid4()),"location":location,"guest":"Cliente de prueba",
            "mode":"Domicilio","contact":"demo@example.test","address":"Calle de Prueba",
            "lines":[{"product":product,"quantity":quantity}], **other}


def stock(client, product=8, location=2):
    result = client.get("/api/shop").json()
    return result["products"][product-1]["availability"][str(location)]


@pytest.fixture
def system(tmp_path):
    central = create_app(tmp_path / "central.sqlite3")
    with TestClient(central) as client:
        yield client, central.state.path


def test_permissions_and_seed(system):
    client, path = system
    assert client.get("/").status_code == 200
    assert len(client.get("/api/shop").json()["products"]) == 40
    assert client.get("/api/view/administracion").status_code == 401
    assert login(client,"norte")["location"] == 2
    assert action(client,"usuario",name="otra").status_code == 403
    assert action(client,"cupo",location=2,product=8,amount=10).status_code == 403
    assert action(client,"conteo",location=3,product=8,amount=1).status_code == 403
    assert login(client,"gerente")["role"] == "Gerente"
    assert action(client,"ajuste",location=2,product=8,amount=1,reason="Prueba").status_code == 403
    login(client,"admin")
    assert client.get("/api/view/administracion").status_code == 200
    assert action(client,"usuario",name="temporal",role="Secretaria de operaciones",location=2,password=PASSWORD).is_success
    user = login(client,"temporal")
    login(client,"admin")
    with transaction(path) as db:
        user_id = db.execute("SELECT id FROM users WHERE name=?",(user["name"],)).fetchone()[0]
    assert action(client,"desactivar",id=user_id).is_success
    assert client.post("/api/login",json={"name":"temporal","password":PASSWORD}).status_code == 401


def test_web_reservation_dispatch_cancel_and_race(system):
    client,_ = system
    assert stock(client) == 10
    order = payload(quantity=8)
    receipt=client.post("/api/shop",json=order).json()
    assert receipt["codigo"].startswith("CA-")
    assert client.post("/api/shop",json=order).json()==receipt
    assert stock(client) == 2
    login(client,"norte")
    assert action(client,"preparar",code=receipt["codigo"]).is_success
    assert action(client,"despachar",code=receipt["codigo"]).is_success
    assert action(client,"entregar",code=receipt["codigo"]).is_success
    tracking=client.get("/api/track/"+receipt["codigo"]).json()
    assert [row["estado"] for row in tracking["historial"]]==["Confirmada","En preparación","Despachada","Entregada"]
    assert "contact" not in tracking and "address" not in tracking
    assert stock(client) == 2
    other = payload()
    assert client.post("/api/shop",json=other).is_success
    assert stock(client) == 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(lambda _: client.post("/api/shop",json=payload()).status_code,range(2)))
    assert sorted(answers) == [200,409]
    for _ in range(2):
        assert action(client,"cancelar",code=other["id"],reason="Anulación solicitada").is_success
    assert stock(client) == 1
    assert client.get("/api/track/"+other["id"]).json()["estado"] == "Cancelada"


def test_purchases_transfers_and_inventory(system):
    client,path = system
    login(client,"norte")
    login(client,"admin")
    supplier=action(client,"proveedor",name="Proveedor de aceptación",identity="TEST-001",
                    phone="025550001",email="scm@example.test").json()["id"]
    assert action(client,"asociar",supplier=supplier,product=1,code="ARROZ-01",amount=79).is_success
    login(client,"norte")
    order={"location":2,"supplier":supplier,"expected":str(date.today()),
           "lines":[{"product":1,"quantity":100,"discount":100}]}
    purchase=client.post("/api/purchases",json=order).json()["id"]
    before=stock(client,1)
    first={"id":str(uuid4()),"reference":"ENT-001","lines":[{"product":1,"quantity":40}]}
    second={"id":str(uuid4()),"reference":"ENT-002","lines":[{"product":1,"quantity":60}]}
    url=f"/api/purchases/{purchase}/deliveries"
    assert client.post(url,json=first).status_code==409
    assert action(client,"enviar-compra",id=purchase).is_success
    assert action(client,"aprobar",id=purchase).status_code==403
    login(client,"gerente")
    assert action(client,"aprobar",id=purchase).is_success
    assert stock(client,1)==before
    login(client,"norte")
    reply=client.post(url,json=first).json()
    assert reply["estado"]=="Recibida parcialmente"
    assert client.post(url,json=first).json()==reply
    assert stock(client,1)==before+40
    detail=client.get(f"/api/purchases/{purchase}").json()
    assert detail["lineas"][0]["pendientes"]==60 and detail["total_centavos"]==7800
    excessive={**second,"lines":[{"product":1,"quantity":61}]}
    assert client.post(url,json=excessive).status_code==409
    assert client.post(url,json=second).json()["estado"]=="Recibida"
    assert client.post(url,json=first).json()==reply
    assert stock(client,1)==before+100
    before+=97
    source = stock(client,1,1)
    transfer = action(client,"transferir",location=1,target=2,product=1,amount=2).json()["id"]
    assert stock(client,1,1) == source-2
    for _ in range(2):
        assert action(client,"recibir-transferencia",id=transfer).is_success
    assert stock(client,1) == before+5
    with transaction(path) as db:
        assert db.execute("SELECT COUNT(*) FROM movements WHERE origin=?",(f"Transferencia {transfer}",)).fetchone()[0] == 2


def test_offline_restart_retry_and_incident(system,tmp_path):
    client,central_path = system
    branch_path = tmp_path / "norte.sqlite3"
    assert stock(client) == 10
    login(client,"admin")
    quota = action(client,"cupo",location=2,product=8,amount=10).json()["id"]
    assert stock(client) == 0
    def branch_app():
        return create_app(branch_path,2,"http://testserver",transport=client,auto_sync=False)

    with TestClient(branch_app()) as branch:
        login(branch,"norte")
        assert branch.post("/api/branch/sincronizar").json()["connected"]
        assert branch.post("/api/branch/corte").json()["cut"]
        order = payload(quantity=10)
        local=branch.post("/api/local-customer",json={"name":"Contacto offline","phone":"099555001"}).json()
        order["customer"]=local["id"]
        first=branch.post("/api/sale",json=order).json()
        assert first["state"]=="Pendiente" and first["codigo"].startswith("CA-")
        assert branch.post("/api/sale",json=order).json()==first
        assert client.get("/api/track/"+first["codigo"]).status_code==404
        assert branch.post("/api/sale",json=payload()).status_code == 409
        assert branch.get("/api/branch").json()["sync"]["pending"] == 1
        assert client.post("/api/shop",json=payload()).status_code == 409

    recovery_point = datetime.now(timezone.utc).isoformat()
    backups = [copy_database(file,tmp_path / "copies" / file.name) for file in (central_path,branch_path)]
    started = perf_counter()
    restored = [copy_database(file,tmp_path / "restored" / file.name) for file in backups]
    with transaction(restored[0]) as db:
        assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 50
        assert db.execute("SELECT COUNT(*) FROM movements").fetchone()[0] > 32
    with transaction(restored[1]) as db:
        assert db.execute("SELECT COUNT(*) FROM events WHERE state='Pendiente'").fetchone()[0] == 1
        assert db.execute("SELECT remaining FROM quotas WHERE id=?",(quota,)).fetchone()[0] == 0
        latest = db.execute("SELECT created FROM events ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    elapsed = perf_counter()-started
    print(f"Restauración de dos bases y verificación: {elapsed:.3f} s")
    if output := os.getenv("ANDINA_RECOVERY_EVIDENCE"):
        target = Path(output)
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps({
            "escenario": "Restauración local a archivos independientes",
            "duracion_segundos": round(elapsed,4),
            "inicio_respaldo_utc": recovery_point,
            "ultimo_evento_pendiente_restaurado_utc": latest,
            "pedidos_centrales_verificados": 50,
            "eventos_pendientes_verificados": 1
        },ensure_ascii=False,indent=2),encoding="utf-8")

    with TestClient(branch_app()) as branch:
        login(branch,"norte")
        assert branch.get("/api/branch").json()["sync"]["cut"]
        assert branch.get("/api/branch").json()["sync"]["pending"] == 1
        branch.post("/api/branch/perder-confirmacion")
        assert branch.post("/api/branch/reconectar").json()["pending"] == 1
        assert branch.post("/api/branch/sincronizar").json()["pending"] == 0
    with transaction(central_path) as db:
        assert db.execute("SELECT stock FROM inventory WHERE location=2 AND product=8").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM movements WHERE origin=?",(order["id"],)).fetchone()[0] == 1
    headers = {"Authorization":"Bearer "+DEMO_KEY}
    bad = {"id":order["id"],"actor":"norte","created":str(date.today()),
           "lines":[{"product":8,"quantity":1,"quota":quota,"price":370}]}
    assert client.post("/api/exchange/2",json={"events":[bad]}).status_code == 401
    result = client.post("/api/exchange/2",headers=headers,json={"events":[bad]}).json()
    assert result["results"][0]["state"] == "Rechazado"
    login(client,"gerente")
    incident = client.get("/api/view/incidencias").json()["Incidencias"][0]
    assert incident["evento"] == order["id"]
    assert client.get("/api/track/"+first["codigo"]).json()["estado"]=="Entregada"
    login(client,"norte")
    assert client.get("/api/customers/"+str(local["id"])).json()["ventas"][0]["codigo"]==first["codigo"]
    login(client,"gerente")
    assert action(client,"revisar",id=incident["id"]).is_success
    assert stock(client) == 0


def test_close_and_indicators(system,tmp_path):
    client,_ = system
    login(client,"admin")
    quota = action(client,"cupo",location=2,product=8,amount=6).json()["id"]
    assert stock(client) == 4
    app = create_app(tmp_path/"branch.sqlite3",2,"http://testserver",transport=client,auto_sync=False)
    with TestClient(app) as branch:
        login(branch,"norte")
        branch.post("/api/branch/sincronizar")
        assert branch.post("/api/sale",json=payload(quantity=2)).is_success
        branch.post("/api/branch/corte")
        assert action(client,"cerrar-cupo",code=quota).is_success
        assert stock(client) == 4
        branch.post("/api/branch/reconectar")
        assert branch.post("/api/sale",json=payload()).status_code == 409
        branch.post("/api/branch/sincronizar")
        assert stock(client) == 8
    login(client,"gerente")
    report = client.get("/api/view/panel").json()
    indicators = report["Indicadores"]
    assert len(indicators) == 6
    assert indicators[0]["inicial"] == "1.200"
    assert indicators[1]["medido"] == "66.7%"
    with transaction(system[1]) as db:
        canceled,total=db.execute("""SELECT SUM(state='Cancelado' AND lower(reason)='falta de stock'),COUNT(*)
            FROM orders WHERE channel='Web' AND date(created)=date('now')""").fetchone()
    assert indicators[3]["medido"] == f"{canceled/total:.1%}"
    assert indicators[4]["medido"] == indicators[5]["medido"] == "Sin medición"
    assert client.get("/api/contabilidad.csv").is_success


def test_seed_and_migration_are_idempotent(system):
    client,path=system
    login(client,"admin")
    with transaction(path) as db:
        expected={table:db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in
                  ("users","orders","movements","products","suppliers","customers","purchases","transfers","counts")}
        assert expected["users"]==4 and expected["products"]==40 and expected["suppliers"]==8
        assert expected["customers"]==30 and expected["orders"]>=50
        assert expected["purchases"]>=12 and expected["transfers"]>=6 and expected["counts"]>=12
        assert db.execute("SELECT COUNT(DISTINCT category) FROM products").fetchone()[0]==6
        assert db.execute("SELECT COUNT(DISTINCT tracking) FROM orders").fetchone()[0]==expected["orders"]
    initialize(path)
    initialize(path)
    with transaction(path) as db:
        assert {table:db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in expected}==expected
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


def test_sale_in_crm_and_bi(system):
    client,path=system
    login(client,"centro")
    created=action(client,"cliente",name="Cliente nuevo",identity="AC-098",email="nuevo@example.test",address="Calle ficticia").json()["id"]
    sale=payload(product=1,location=3,customer=created)
    result=client.post("/api/sale",json=sale).json()
    assert result["estado"]=="Entregada"
    assert client.post("/api/sale",json=sale).json()==result
    assert client.get("/api/track/"+result["codigo"]).json()["estado"]=="Entregada"
    assert action(client,"nota-cliente",id=created,reason="Consulta de entrega").is_success
    profile=client.get(f"/api/customers/{created}").json()
    assert profile["resumen"]["compras"]==1 and len(profile["notas"])==1
    assert profile["ventas"][0]["codigo"]==result["codigo"]
    login(client,"gerente")
    assert client.get("/api/view/panel?site=3&channel=Caja").json()["Ventas por canal"][0]["operaciones"]==1
    with transaction(path) as db:
        assert db.execute("SELECT COUNT(*) FROM movements WHERE origin=?",(sale["id"],)).fetchone()[0]==1
