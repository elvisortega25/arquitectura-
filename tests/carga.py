import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.storage import PASSWORD, transaction


def run():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "carga.sqlite3"
        with TestClient(create_app(path)) as client:
            login = client.post("/api/login",json={"name":"admin","password":PASSWORD})
            login.raise_for_status()
            client.post("/api/action/entrada",json={
                "location":3,"product":1,"amount":2400,"reason":"Preparación de prueba aislada"
            }).raise_for_status()
            client.post("/api/login",json={"name":"centro","password":PASSWORD}).raise_for_status()

            def sale(_index):
                response = client.post("/api/sale",json={
                    "id":str(uuid4()),"location":3,"lines":[{"product":1,"quantity":1}]
                })
                response.raise_for_status()

            begin = perf_counter()
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(sale,range(2400)))
            seconds = perf_counter()-begin
            with transaction(path) as db:
                transactions = db.execute("SELECT COUNT(*) FROM orders WHERE location=3 AND channel='Caja' AND state='Confirmado'").fetchone()[0]
                balance = db.execute("SELECT stock FROM inventory WHERE location=3 AND product=1").fetchone()[0]
            assert transactions == 2400 and balance == 25
            return dict(fecha=str(date.today()),operaciones=transactions,segundos=round(seconds,3),
                        concurrencia=8,stock_final=balance,patron="Ventas de caja de una unidad de un mismo SKU en Centro")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--salida",type=Path)
    args = parser.parse_args()
    result = json.dumps(run(),ensure_ascii=False,indent=2)
    if args.salida:
        args.salida.parent.mkdir(parents=True,exist_ok=True)
        args.salida.write_text(result,encoding="utf-8")
    print(result)
