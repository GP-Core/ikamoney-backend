# Cifrado de campos sensibles · T53b (IC-14, RNF-19)

Los montos sensibles se guardan **cifrados con AES-256-GCM** en la base de datos. La llave vive en una variable de entorno, nunca en el código ni en la base.

## Qué se cifra

| Tabla | Columnas |
|---|---|
| `tarjeta` | `limite_credito`, `saldo_actual` |
| `deuda` | `monto_original`, `saldo_actual`, `pago_mensual` |
| `plan_msi` | `monto_original`, `monto_mensualidad` |
| `estado_cuenta` | `saldo_al_corte`, `pago_minimo`, `pago_no_intereses` |
| `movimiento` | `monto`, `monto_extraido` |
| `ingreso` | `monto` |
| `gasto` | `monto` |

**Ingresos y gastos (22-nov-2026):** `ingreso.monto` y `gasto.monto` también se cifran. Ninguna consulta SQL los filtra, ordena ni suma (los totales de `movimientos` y `proyeccion` se calculan en Python), así que no cambió ningún cálculo. Como las demás, esas dos columnas ya no tienen `CHECK` de monto: `monto > 0` lo valida el esquema (`MovimientoCrear`).

**Quedan sin cifrar, a propósito:** las tasas, los días de corte y pago, los nombres de tarjetas y deudas, las descripciones y fechas de ingresos y gastos, y `score_historial` (guarda proporciones, no saldos).

**Si tu base es anterior al 22-nov-2026**, `ingreso.monto` y `gasto.monto` están en `DECIMAL`: corre `python -m app.migrar_cifrado --simular` y luego `--confirmo-respaldo` (o recrea la base). Los `CHECK` se llaman `ck_ingreso_monto_positivo` / `ck_gasto_monto_positivo` en `db/schema.sql` y `ck_ingreso_monto` / `ck_gasto_monto` si la base salió de los modelos; el script quita los dos nombres.

`estado_cuenta` y `movimiento` todavía no los escribe ningún endpoint; ya están listos para cuando exista `/estados-cuenta/confirmar`.

## Cómo funciona

- `app/core/cifrado.py`. Cada valor se guarda como `v1:` + base64(nonce de 12 bytes ‖ texto cifrado ‖ etiqueta). El nonce es aleatorio: el mismo monto da un resultado distinto cada vez.
- Es transparente para el resto del código: el tipo `DineroCifrado` (`app/models/finanzas.py`) cifra al escribir y devuelve `Decimal` al leer. Los servicios, el score, la proyección y el priorizador no cambiaron.
- Cada columna tiene su **contexto** (`tarjeta.saldo_actual`) como dato autenticado: un valor copiado a otra columna no descifra. Un valor alterado tampoco (la etiqueta GCM lo detecta).
- El prefijo `v1:` permite rotar la llave o el formato más adelante.
- Un valor **sin** prefijo se lee como número en claro. Es lo que hace segura la migración (se puede repetir o interrumpir) y no es un modo de operación: la API siempre escribe cifrado.
- **Sin `CIFRADO_LLAVE` válida la API no arranca**, para no guardar nada en claro por descuido.

## La llave

```sh
python -c "import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Va en `CIFRADO_LLAVE` del `.env` del servidor (el `.env.example` ya la lista). Reglas:

- **Guárdala aparte del respaldo de la base** (gestor de contraseñas, bóveda). Un respaldo sin la llave no sirve para nada, y una llave perdida significa **datos perdidos para siempre**: no hay forma de recuperarlos.
- Una llave distinta para producción y para desarrollo. No se sube al repositorio.
- Cambiar la llave de una base ya cifrada **rompe la lectura**: no se cambia a mano en el `.env`, se **rota** con `python -m app.rotar_llave` (ver "Rotar la llave").

## Rotar la llave

Cuando la llave se filtró, la persona que la conocía ya no está en el equipo, o toca el cambio periódico. `app/rotar_llave.py` descifra cada valor con la llave anterior y lo vuelve a cifrar con la nueva. Es solo DML (sin `ALTER`), así que corre en **una transacción**: o rota todo o no cambia nada.

```sh
docker compose exec api python -m app.rotar_llave --simular                # cuenta lo que rotaría; no escribe
docker compose exec api python -m app.rotar_llave --confirmo-respaldo      # rota
```

Procedimiento:

1. **Genera la llave nueva** (misma orden de arriba) y guárdala aparte, junto con la anterior.
2. **Respaldo** de la base (`mysqldump`, como en la migración) guardado fuera del servidor.
3. **Detén la API:** `docker compose stop api`. Si siguiera escribiendo, lo que guarde con la llave vieja quedaría sin rotar.
4. En el `.env` del servidor: `CIFRADO_LLAVE_ANTERIOR=<la llave de hoy>` y `CIFRADO_LLAVE=<la nueva>`.
5. `--simular` y luego `--confirmo-respaldo`. Cubre **todas** las columnas de la tabla de arriba, también `cuenta.saldo_disponible`.
6. **Quita `CIFRADO_LLAVE_ANTERIOR` del `.env`** y levanta la API: `docker compose up -d api`. Entra a la app y revisa que el balance y el score den lo de antes.
7. Conserva la llave anterior junto con el respaldo previo hasta confirmar que todo funciona; después se destruye. Los respaldos hechos **antes** de rotar solo se pueden leer con la llave anterior: guarda cada respaldo con la llave que le corresponde.

Qué verifica: antes de rotar toma una foto (filas, no nulos y suma de cada columna) y después vuelve a leer todo **solo con la llave nueva**; si una suma cambia, o un valor no descifra ni con la anterior ni con la nueva, no confirma nada. Se puede repetir: lo que ya está con la llave nueva se salta, así que una ejecución interrumpida se retoma sin riesgo. Un valor en claro (de una migración a medias) se cifra con la nueva.

Pruebas: `tests/api/test_rotar_llave.py` (SQLite). Como en la migración, **no se probó contra un MySQL real**: antes de usarlo en la base real, pruébalo en una copia.

## Lo que cambia para quien programa

- **No se puede filtrar, ordenar ni sumar por estas columnas en SQL** (`WHERE saldo_actual > …`, `ORDER BY`, `SUM`). Revisado el 17-nov: ninguna consulta de la app lo hace; todo cálculo se hace en Python sobre los objetos (proyección, score, priorizador). Un `ORDER BY` nuevo sobre estas columnas ordenaría texto cifrado sin sentido.
- **Sin CHECK de monto en la base** para estas columnas (no se pueden evaluar sobre texto cifrado): `limite_credito >= 0`, `saldo_actual >= 0`, `monto_original > 0`, `monto_mensualidad > 0`, el de coherencia del plan MSI y `movimiento.monto >= 0`. La validación vive en los esquemas Pydantic y en `services/msi.validar_plan`, y las pruebas de `tests/api/test_revision_t54.py` comprueban que el servidor las aplica. `estado_cuenta` y `movimiento` no tienen endpoint de escritura, así que quien lo agregue debe validar ahí.
- Los reportes a mano en SQL ya no ven montos. Para inspeccionar datos hay que pasar por la app.
- Los datos de `seed_demo.py` se cifran como cualquier otro: necesita `CIFRADO_LLAVE`.

## Migración de una base con datos

```sh
docker compose exec api python -m app.migrar_cifrado --simular                       # solo dice qué haría
docker compose exec api python -m app.migrar_cifrado --confirmo-respaldo             # cifra
docker compose exec api python -m app.migrar_cifrado --revertir --confirmo-respaldo  # vuelve a claro
```

Qué hace, en orden: foto de cada columna (filas, no nulos, suma) → quita los CHECK de monto → `ALTER` a `VARCHAR(96)` → **en una sola transacción** cifra fila por fila, vuelve a leer todo y compara con la foto; si algo no cuadra, revierte. Es repetible: lo ya cifrado se salta. `--revertir` hace el camino inverso y recrea los CHECK de `db/schema.sql`.

### Procedimiento para la base real

El `ALTER` de MySQL no es transaccional, así que **la API va detenida** mientras corre. Es lo más riesgoso de la entrega: sigue el orden.

1. **Genera la llave** y guárdala aparte (ver arriba). Ponla en el `.env`.
2. **Respaldo:** `docker compose exec db mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --no-tablespaces ikamoney > respaldo-antes-de-cifrar.sql`. Comprueba que el archivo pesa algo y guárdalo fuera del servidor.
3. **Prueba en una copia primero:** levanta un MySQL aparte, carga el respaldo y corre la migración ahí (`--simular`, luego real, luego `--revertir`). Compara con el recorrido de números del perfil de T25 (score 78, flujo 3,838.00, acumulado 8,838.00).
4. **En la base real:** `docker compose stop api` → `--simular` → `--confirmo-respaldo` → `docker compose up -d api` (con el código nuevo y la llave en el `.env`).
5. **Verifica:** `SELECT saldo_actual FROM tarjeta LIMIT 3;` debe mostrar `v1:…`; entra a la app y revisa que el balance y el score den lo de antes.
6. **Si algo sale mal:** `--revertir --confirmo-respaldo` (o restaura el respaldo) y vuelve al código anterior.

Efecto secundario conocido: la migración actualiza `actualizado_en` de las filas que toca (MySQL lo hace solo).

### Base nueva

`db/schema.sql` ya crea estas columnas como `VARCHAR(96)` sin CHECK de monto, así que una base nueva no necesita migración, solo la llave. Con `crear_tablas` (producción) los modelos hacen lo mismo.

## Verificación hecha (17-nov-2026)

En un MySQL 8.0 desechable, creado con el `schema.sql` anterior y con datos de ejemplo (NULL, centavos, una tarjeta con límite 0):

| Paso | Resultado |
|---|---|
| `--simular` | No escribió; listó los CHECK correctos de cada tabla |
| Migración real | 18 valores cifrados; en la base `tarjeta.saldo_actual` pasó a `varchar(96)` con `v1:…`, los `NULL` siguieron siendo `NULL`; conteos y sumas idénticos |
| La app sobre la base migrada | El ORM leyó los `Decimal` correctos, el motor de balance los usó, un `INSERT` nuevo funcionó con los CHECK ya quitados |
| Repetirla | 0 valores tocados |
| `--revertir` | `DECIMAL(12,2)` otra vez, CHECK recreados; el volcado coincide con el original salvo `actualizado_en` |
| `schema.sql` nuevo en un MySQL limpio | Carga sin errores: 13 tablas y las 12 columnas en `varchar(96)` |

Las pruebas de `pytest` (SQLite) cubren la parte de datos de la migración, la ida y vuelta, el aislamiento de la llave y que la API responde lo mismo con la base cifrada o en claro; **no cubren el DDL**, que solo se probó en MySQL como arriba. Con la suite completa: `tests/unit/test_cifrado.py` y `tests/api/test_cifrado_datos.py`.

## Pendiente

- Cifrado en reposo del volumen y de los respaldos de MySQL, que es otra capa: este cifrado protege los campos, no los nombres ni las fechas.

## `resumen_mensual` no se cifra (T33)

La foto mensual (`resumen_mensual`: totales de ingresos, gastos, MSI y deuda, y % de utilización) guarda `DECIMAL` en claro, igual que `ingreso` y `gasto`, como definen T18 y `db/schema.sql`. Es una decisión consciente: se puede cifrar más adelante (hay que recrear la tabla y migrar).
