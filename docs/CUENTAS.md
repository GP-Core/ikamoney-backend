# Cuentas y movimientos

Una **cuenta** es dónde vive el dinero del usuario: tarjeta de crédito, débito, ahorro, efectivo, monedero u otra. Un **movimiento** es una operación en una cuenta (cargo, pago, abono…). Hasta ahora el modelo solo conocía tarjetas de crédito, y un movimiento solo existía como línea de un estado de cuenta en PDF.

No confundir:

| Nombre | Qué es |
|---|---|
| `cuenta` (tabla) | Dónde vive el dinero. Tiene `usuario_id` y `tipo` |
| `/api/v1/cuentas` | CRUD de esas cuentas y de sus movimientos |
| `/api/v1/cuenta` (singular) | Borra la **cuenta de usuario** (T56) |
| `/api/v1/movimientos` | Ingresos y gastos **planeados o recurrentes** (tablas `ingreso` y `gasto`) |
| `/api/v1/cuentas/{id}/movimientos` | Lo que **de verdad pasó** en una cuenta (tabla `movimiento`) |

## Modelo

```
usuario
 └─ cuenta (id, usuario_id, tipo, nombre, banco?, ultimos_4?, saldo_disponible? cifrado, activa)
      │     UNIQUE (id, usuario_id)     tipo: credito | debito | ahorro | efectivo | monedero | otro
      ├─ tarjeta  (id = cuenta.id: limite_credito, saldo_actual, dia_corte, dia_pago, tasa_anual)
      │     ├─ plan_msi       (+ usuario_id)
      │     └─ estado_cuenta  (+ usuario_id, UNIQUE (id, tarjeta_id))
      └─ movimiento (usuario_id, cuenta_id, estado_cuenta_id NULL, …)
```

- **Herencia por tablas unidas.** `Tarjeta(Cuenta)`: `tarjeta.id` es FK a `cuenta.id`. Para el código sigue siendo `Tarjeta` (`Tarjeta.usuario_id`, `Tarjeta.nombre`, `select(Tarjeta)`), y los ids y respuestas de `/tarjetas` no cambiaron. `tipo` guarda los seis valores; el discriminador de SQLAlchemy es una expresión (`credito` u `otra`), así que `Tarjeta.__init__` escribe `tipo='credito'`.
- **Propiedad garantizada por la base.** `plan_msi` y `estado_cuenta` llevan `(tarjeta_id, usuario_id) → cuenta (id, usuario_id)`; `movimiento` lleva `(cuenta_id, usuario_id) → cuenta (id, usuario_id)`. Una fila hija no puede tener un `usuario_id` distinto al de su cuenta, ni siquiera saltándose los servicios.
- **`estado_cuenta_id` es opcional.** Si se manda, `(estado_cuenta_id, cuenta_id) → estado_cuenta (id, tarjeta_id)` obliga a que el estado sea de esa misma cuenta. Con `NULL` la FK no se evalúa.
- **Checks.** `origen = 'extraido'` exige `estado_cuenta_id` (CHECK en la base). Que `plan_msi_id` solo se use con `tipo = 'mensualidad_msi'` **no** es CHECK: MySQL no admite un CHECK sobre una columna con FK `ON DELETE SET NULL` (error 3823). Lo valida `services/movimientos_cuenta.py`.
- **Cifrado.** `cuenta.saldo_disponible` va cifrado como los demás montos de saldo. `ingreso` y `gasto` siguen en claro (sin cambio).
- **Borrado.** Borrar una `cuenta` arrastra por cascada su `tarjeta`, estados, MSI y movimientos. `services/cuenta.py` (borrar la cuenta de usuario) borra por `usuario_id` en cada tabla, y `tarjeta` por id antes que `cuenta`, porque un `DELETE` masivo de una tabla heredada no ve las columnas de la base.

## Reglas de negocio

- **Tipos de movimiento por cuenta.** Crédito: `cargo`, `pago`, `interes`, `comision`, `mensualidad_msi`. Las demás: `cargo` y `abono`. En crédito el dinero que entra es un `pago`; `abono` es solo para las demás.
- **Totales.** Entradas = `abono` + `pago`; salidas = `cargo`, `interes`, `comision`, `mensualidad_msi`. Lo `descartado` no suma.
- Fecha no futura. Cuenta inactiva no recibe movimientos (400 `CUENTA_INACTIVA`).
- `plan_msi_id` debe ser un plan de **esa** tarjeta (404 `MSI_NO_ENCONTRADO` si no) y solo con `mensualidad_msi`.
- Las tarjetas de crédito se registran, editan y borran en `/tarjetas`; en `/cuentas` aparecen al listar, y crear, editar o borrar una responde 422 `USAR_TARJETAS`. El tipo de una cuenta no se edita.
- Editar una línea extraída de un PDF la marca `corregido` y llena `corregido_en`; lo leído del PDF queda en las columnas `*_extraido(a)`.
- **Por ahora los movimientos no cambian `saldo_actual` ni `saldo_disponible`, ni alimentan la proyección ni el score.**

## Endpoints

Todos bajo `/api/v1`, con JWT. Una cuenta o movimiento ajeno responde 404, igual que uno inexistente.

| Método y ruta | Qué hace |
|---|---|
| `GET /cuentas?activa=&tipo=` | Todas las cuentas, incluidas las tarjetas (con `limite_credito` y `saldo_actual`) |
| `POST /cuentas` | Crea una que no es de crédito (201) |
| `GET /cuentas/{id}` | Detalle |
| `PUT /cuentas/{id}` | Edita lo enviado (nombre, banco, ultimos_4, saldo_disponible, activa) |
| `DELETE /cuentas/{id}` | Borra la cuenta y sus movimientos; responde `movimientos_eliminados` |
| `GET /cuentas/{id}/movimientos?mes=AAAA-MM&estado_cuenta_id=` | Movimientos del mes (por defecto el actual) con `totales`. Con `estado_cuenta_id` y sin `mes`, todas las líneas de ese estado |
| `POST /cuentas/{id}/movimientos` | Registra uno a mano (201, `origen='manual'`, `estado_revision='confirmado'`) |
| `PUT /cuentas/{id}/movimientos/{mov_id}` | Edita lo enviado |
| `DELETE /cuentas/{id}/movimientos/{mov_id}` | Elimina |

Códigos propios: `CUENTA_NO_ENCONTRADA`, `USAR_TARJETAS`, `TIPO_NO_APLICA`, `CUENTA_INACTIVA`, `MSI_SOLO_MENSUALIDAD`; además `MOVIMIENTO_NO_ENCONTRADO`, `MSI_NO_ENCONTRADO`, `CATEGORIA_NO_ENCONTRADA`, `FECHA_INVALIDA` y `MONTO_INVALIDO`.

También cambió `GET /msi?tarjeta_id=<ajena>`: ahora responde 404 y no una lista vacía.

## Cómo recrear la base

No hay migración desde la estructura anterior (no hay datos de producción): se recrea.

```sh
docker compose down -v
docker compose up --build -d
docker compose exec api python -m app.crear_tablas
```

`db/schema.sql` (14 tablas) es la referencia y la que monta el Compose de desarrollo; `docker-compose-prod.yml` crea las tablas desde los modelos. `app.migrar_cifrado` no toca `cuenta`: nació cifrada.

## Verificación

- Pruebas: `tests/unit/test_restricciones_propiedad.py` (la base rechaza filas de otro dueño), `tests/api/test_cuentas.py`, `tests/api/test_movimientos_cuenta.py`; `test_cuenta.py` borra también una cuenta de débito con movimientos.
- MySQL 8 (contenedor desechable, sin tocar el de desarrollo): `schema.sql` y las tablas de los modelos se comportan igual. Un `INSERT` con `usuario_id` ajeno falla con el error 1452; un movimiento ligado al estado de cuenta de otra tarjeta, también; `origen='extraido'` sin estado falla con el 3819; el borrado en cascada y `DELETE /api/v1/cuenta` funcionan sin el error 1451.

## Pendiente (fuera de esta fase)

- Que los movimientos alimenten saldos, proyección, score y alertas.
- `POST /estados-cuenta/confirmar`: guardar las líneas extraídas (con `estado_cuenta_id`) en una transacción.
- Deudas con pagos semanales (por ejemplo una tanda de 10 semanas): hoy se registra como gasto fijo semanal con `fecha_fin`.
- Extraer estados de cuenta de débito: el prompt validado (T08) es solo de crédito.
