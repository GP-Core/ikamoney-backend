# T33: balance y proyección (`GET /api/v1/proyeccion`)

Fórmulas en `app/services/formulas.py` (T25) y carga de datos en `app/services/proyeccion.py`. Solo lee.

## Parámetros

| Parámetro | Valor |
|---|---|
| `meses` | 3 a 24. **Por defecto 6** (RF-36 y US 6.4). `formulas.HORIZONTE_DEFECTO = 12` no cambia: lo usan el simulador y el priorizador |
| `ahorro_inicial` | Opcional. Si no se manda, es la **suma de `saldo_disponible`** de las cuentas activas de tipo `debito`, `ahorro`, `efectivo` y `monedero` (T25: "efectivo y débito"); las tarjetas no cuentan. Si se manda (incluso `0`), ese valor manda |

`supuestos.origen_ahorro` dice de dónde salió: `"cuentas"` o `"parametro"`. El saldo va cifrado, así que se suma en Python y no en SQL.

## Foto mensual (`resumen_mensual`)

Tabla de T18 con una fila por usuario y mes: ingresos, gastos (fijos + variables), mensualidades MSI, deuda total (tarjetas + deudas) y utilización de crédito. `app/services/resumen_mensual.py`:

- Usa los mismos datos que Balance (mes 1 de la proyección), así que coinciden.
- Se actualiza en `recalcular()` (cada escritura) y en la revisión diaria: **solo el mes en curso**. Al cambiar de mes la fila anterior ya no se toca (no se recalcula hacia atrás). Si un usuario no escribe nada en todo un mes, la revisión diaria no reconstruye ese mes.
- Los montos van en `DECIMAL`, **sin cifrar** (como `ingreso` y `gasto`; ver `docs/CIFRADO.md`).
- El CHECK de `schema.sql` (periodo = día 1) no está en el modelo: el servicio siempre guarda el día 1.
- Todavía no hay endpoint que la lea; es el insumo para las gráficas de historial.
