# Comercial Andina S.A.

Prototipo local con FastAPI, Uvicorn, HTML/JavaScript, Jinja2 y SQLite. El
backend modular está en `backend/`, las pantallas en `frontend/` y el
esquema y las bases de cada instancia en `database/`.

## Inicio en Windows

Desde PowerShell, en la carpeta del proyecto:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe iniciar.py
```

Abre [Central y tienda virtual](http://127.0.0.1:8000) y
[Caja de Sucursal Norte](http://127.0.0.1:8001). Mantén la terminal abierta.
Si necesitas ejecutar las instancias por separado, inicia una con
`.venv/Scripts/python.exe -m backend.app` y la otra con el mismo comando
en otra terminal, después de configurar `$env:ANDINA_BRANCH='2'` y
`$env:ANDINA_PORT='8001'`. `ANDINA_DB`, `ANDINA_CENTRAL` y
`ANDINA_SYNC_KEYS` permiten configurar el archivo SQLite, la URL central
y las claves por ubicación. La configuración que trae el prototipo es local
y usa credenciales de demostración.

## Credenciales, perfiles y sucursales

| Usuario | Contraseña de prueba | Perfil | Ubicación asignada | Acceso |
| --- | --- | --- | --- | --- |
| `admin` | `Andina2026!` | Administrador | Global | Central |
| `gerente` | `Andina2026!` | Gerente | Global | Central |
| `norte` | `Andina2026!` | Secretaria de operaciones | Sucursal Norte | Central y caja Norte |
| `centro` | `Andina2026!` | Secretaria de operaciones | Sucursal Centro | Central |

- **Administrador** gestiona cuentas, catálogo, cupos offline y ajustes de inventario.
- **Gerente** consulta indicadores e incidencias de todas las ubicaciones y aprueba compras.
- **Secretaria de operaciones** registra ventas, clientes, compras y transferencias dentro de su alcance.

| Ubicación | Cuenta operativa inicial | Punto de entrada |
| --- | --- | --- |
| Bodega central | Sin cuenta propia de demostración | [Central](http://127.0.0.1:8000) |
| Sucursal Norte | `norte` | [Caja Norte](http://127.0.0.1:8001) y [Central](http://127.0.0.1:8000) |
| Sucursal Centro | `centro` | [Central](http://127.0.0.1:8000) |
| Sucursal Sur | Sin cuenta inicial. El administrador puede crearla. | [Central](http://127.0.0.1:8000) |

La tienda virtual y el seguimiento de pedidos admiten invitados.

El primer arranque crea `database/central.sqlite3` y
`database/sucursal-2.sqlite3`. La carga de demostración se ejecuta solo una vez
por archivo. La base anterior, `backend/andina.sqlite3`, se conserva como
archivo aparte. El esquema de esta versión empieza con la carga ficticia,
sin importar filas de la versión anterior.

## Recorridos de la ampliación

- **Compra parcial.** En Proveedores, entra como administrador, registra una ficha
  y usa **Asociar producto y costo**. Como secretaria, elige el proveedor en
  Compras, agrega 100 unidades, guarda el borrador y envíalo a aprobación.
  Como gerente, apruébalo. De vuelta como secretaria, abre la orden y
  registra dos recepciones de 40 y 60 con referencias distintas. El pendiente
  baja de 100 a 60 y después a cero. Puedes contrastar ambas entradas
  desde el historial de inventario.
- **Venta y CRM.** Como `centro`, abre Ventas y pedidos, selecciona un
  cliente y agrega productos. Al confirmar, abre el comprobante, copia su
  código o entra a **Seguimiento público**. Abre **Ficha del cliente** para
  revisar la venta. En Norte, realiza la venta desde la caja de la sucursal.
- **Pedido web.** En Tienda virtual selecciona retiro o domicilio, indica
  el contacto, elige el despacho y confirma. Como secretaria de la
  ubicación, abre Ventas y atiende el pedido hasta entregarlo. La
  disponibilidad baja al confirmar y el físico baja al entregar o despachar.
- **Reposición.** Desde Inventario, filtra por stock bajo y usa **Transferir
  desde bodega** o **Compra sugerida**. Confirma la salida y recibe la
  transferencia desde Compras. El destino muestra unidades en tránsito
  hasta la recepción.
- **Gerencia.** Filtra por fechas, ubicación y canal. Abre los listados de
  ventas, pedidos, conteos y compras desde las cifras del tablero.

Una base nueva incluye 40 productos, 6 categorías, 8 proveedores, 30
clientes, 50 ventas o pedidos, 12 compras, 6 transferencias y 12 conteos.
La carga y las migraciones se ejecutan en el arranque y conservan las filas
de la base modular anterior. Los pedidos anteriores conservan su referencia
original para el seguimiento. Una ficha creada durante un corte se incorpora
a la central cuando se sincroniza la primera venta que la utiliza.

## Demostración del corte

1. En la tienda, comprueba que **Lote offline**, SKU **AND-008**, muestra
   10 unidades en Sucursal Norte.
2. En la central, ingresa como `admin`. En **Administración**, asigna un
   cupo de 10 unidades de ese producto a **Sucursal Norte**. La tienda
   muestra 0 disponibles en esa ubicación.
3. En la caja Norte, ingresa como `norte` y pulsa **Sincronizar ahora**.
   Comprueba el saldo local de 10 y pulsa **Simular corte de 2 h**.
4. Registra las 10 unidades en una venta, o repártelas entre varias ventas.
   La tienda rechaza un pedido de ese lote y la caja bloquea una unidad
   adicional. Si reinicias la sucursal durante el corte, conserva su saldo
   local, el modo de corte y la cola.
5. Pulsa **Perder próxima confirmación** antes de **Reconectar** para probar
   un reenvío. Pulsa **Sincronizar ahora** o espera el siguiente ciclo.
   En la central, entra como `gerente` y verifica el historial, el stock y
   la hora del último reporte de la sucursal. La cola local debe quedar vacía.
6. Para probar un cierre con sobrante, usa otro producto. Tras **Solicitar
   cierre** en Administración, la caja recibe el bloqueo, procesa pendientes
   y confirma el cierre en otro ciclo. La disponibilidad web recupera el
   saldo sobrante solo al completar ese intercambio.

El corte simulado interrumpe la comunicación sucursal-central. La caja depende
del equipo y la red interna que la sirven. En Norte usa siempre el cupo
descargado, incluso cuando hay conexión. Los cambios de cuentas de la central
llegan a la caja al sincronizar. Centro registra ventas desde la central.

## Pruebas, evidencia y respaldo

```powershell
$env:ANDINA_RECOVERY_EVIDENCE='evidencias/recuperacion.json'
.venv/Scripts/python.exe -m pytest -q -s
.venv/Scripts/python.exe -m tests.carga --salida evidencias/carga.json
```

Las pruebas de aceptación usan bases temporales. El escenario de carga emite
2.400 ventas de una unidad del mismo SKU en Centro en un día simulado, con
ocho solicitudes concurrentes y verificación del saldo final. Mide el flujo
local de caja, sin sumar transacciones a la demo. El tablero distingue los
datos observados de las metas de disponibilidad y continuidad. Sus períodos
cierran a medianoche UTC. Las cifras gerenciales de la demo no equivalen a
metas verificadas en producción.

Para respaldar o restaurar, el comando copia una base al destino nuevo con
la API de respaldo de SQLite. Detén ambas instancias para capturar un punto
común si necesitas respaldarlas como conjunto.

```powershell
.venv/Scripts/python.exe -m backend.backup database/central.sqlite3 evidencias/central-copia.sqlite3
.venv/Scripts/python.exe -m backend.backup database/sucursal-2.sqlite3 evidencias/norte-copia.sqlite3
.venv/Scripts/python.exe -m backend.backup evidencias/central-copia.sqlite3 evidencias/restaurado/central.sqlite3
.venv/Scripts/python.exe -m backend.backup evidencias/norte-copia.sqlite3 evidencias/restaurado/norte.sqlite3
```

La prueba automatizada restaura dos copias aisladas y verifica pedidos,
movimientos y la cola pendiente a la fecha del respaldo.
