# Saldos reales

Lo que se registra con una cuenta mueve su saldo, llega a Balance y no se cuenta dos veces.

## Qué hace cada registro

| Se registra… | Con… | Saldo | Balance |
|---|---|---|---|
| Gasto único | Débito, ahorro, efectivo, monedero u otra | Baja | Gasto variable del mes |
| Ingreso único | Las mismas | Sube | Ingreso del mes |
| Compra, interés o comisión | Tarjeta | Sube lo que se debe | No es gasto del mes (T18) |
| Mensualidad MSI | Tarjeta | No cambia | Ya está en lo pendiente de MSI |
| Línea de un estado de cuenta | Tarjeta | No cambia | El saldo viene del estado |
| Pago de tarjeta o préstamo | Desde una cuenta con dinero | Baja los dos | No es gasto |
| Repetición marcada como pagada | Su cuenta | Cambia | Ya estaba como recurrente |

Lo que tiene fecha futura o se repite guarda la cuenta, pero no mueve el saldo hasta que se marca como
pagado (`POST /movimientos/{id}/ocurrencias`); un único se puede marcar cuando llega su fecha.

Al confirmar un estado de cuenta en una tarjeta que ya existe, su saldo es el del PDF **más** los cargos y
**menos** los pagos capturados después de la fecha de corte (mínimo 0). `estado_cuenta.saldo_al_corte` guarda
el del PDF.

## Modelo

- `ingreso.cuenta_id`, `gasto.cuenta_id`: `ON DELETE SET NULL`. Borrar una cuenta no borra gastos.
- `movimiento.afecta_saldo`: solo estos mueven (o deshacen) saldos. Lo anterior a esta función es `0`.
- `movimiento.gasto_id` / `ingreso_id` / `ocurrencia`: la liga y la fecha que cubre. `UNIQUE` por par.
- `movimiento.par_id`: el otro lado de un pago a tarjeta. `deuda_id`: el préstamo que se pagó.
- `movimiento.aplicado` (cifrado): cuánto bajó lo que se debe.

En una base que ya existe: `python -m app.migrar_saldos` (no borra datos; `--simular` muestra el SQL).

## Reglas

- Editar o eliminar deshace exactamente lo que se hizo. Eliminar algo recurrente conserva lo pagado.
- Una compra con tarjeta desde `/movimientos` no crea `gasto`: crea el cargo en la tarjeta
  (`registrado_como: "compra_tarjeta"`). Las suscripciones con tarjeta responden `TARJETA_RECURRENTE`.
- En una cuenta con dinero, un cargo exige categoría y crea su gasto; un abono crea su ingreso.
- El saldo puede quedar negativo (pudo estar desactualizado); la respuesta lo avisa.
- Un estado de cuenta confirmado con saldo absorbe los cargos capturados a mano hasta el corte.
- Préstamos: el primer pago del mes cubre el interés (tasa anual ÷ 12); el resto baja el saldo.

## Proyección

Las fórmulas cuentan el mes completo, así que se arranca con **dinero de hoy + lo del mes ya reflejado**
(gastos y pagos salidos − ingresos recibidos). `supuestos` trae `ahorro_en_cuentas` (hoy),
`reflejado_en_cuentas` y `ahorro_inicial` (con lo que arranca). El `?ahorro_inicial=` también es dinero de
hoy. Un pago hecho cuenta como el pago del mes (`pagado_mes1`), y una repetición pagada, con su monto real:
lo pagado no se vuelve a descontar.
Si se abona más de lo exigido, el balance cuenta todo (es dinero que salió), pero el score, los avisos y el
abono sugerido usan solo lo exigido (`compromisos_exigidos`, `flujo_ordinario`): liquidar deuda no los empeora.

## Endpoints

| Método y ruta | Qué hace |
|---|---|
| `POST /tarjetas/{id}/pagos`, `POST /deudas/{id}/pagos` | `{monto, fecha, desde_cuenta_id}` |
| `POST /movimientos/{id}/ocurrencias` | `{ocurrencia, cuenta_id?, monto?, fecha?}` |
| `DELETE /movimientos/{id}/ocurrencias/{fecha}` | Desmarca y devuelve el dinero |

Un pago se deshace eliminando cualquiera de sus movimientos en `/cuentas/{id}/movimientos`.

## Pendiente

- Gastos domiciliados que se marquen solos con la revisión diaria.
- Suscripciones recurrentes con tarjeta.
