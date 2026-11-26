"""Pagar una tarjeta o un préstamo (docs/SALDOS.md).

Un pago no es un gasto: es mover dinero propio. Sale de una cuenta y baja lo que se debe. Para
deshacerlo se elimina cualquiera de sus movimientos (`services/movimientos_cuenta.eliminar`).
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errores import ApiError, campo_error
from app.models import Cuenta, Movimiento, PlanMsi, Usuario
from app.schemas.pago import PagoCrear, PagoOut
from app.services import cuentas, deudas, fechas, formulas, movimientos_cuenta, saldos, tarjetas
from app.services.comunes import confirmar

CERO = Decimal("0.00")


def _error(codigo: str, mensaje: str, campo: str) -> ApiError:
    return ApiError(422, codigo, mensaje, [campo_error(campo, mensaje)])


def _origen(db: Session, usuario: Usuario, datos: PagoCrear) -> Cuenta:
    cuenta = cuentas.obtener(db, usuario, datos.desde_cuenta_id)
    if cuenta.tipo == "credito":
        raise _error("ORIGEN_NO_VALIDO", "Elige una cuenta con dinero: débito, ahorro, efectivo o monedero.",
                     "desde_cuenta_id")
    if not cuenta.activa:
        raise ApiError(400, "CUENTA_INACTIVA", "No se pueden registrar movimientos en una cuenta inactiva.")
    movimientos_cuenta.validar_fecha(datos.fecha)
    return cuenta


def _mes(fecha: date) -> tuple[date, date]:
    inicio = fecha.replace(day=1)
    return inicio, fechas.ajustar_dia(fecha.year, fecha.month, 31)


def _salida(cuenta: Cuenta, descripcion: str, datos: PagoCrear, **extra) -> Movimiento:
    return Movimiento(usuario_id=cuenta.usuario_id, cuenta_id=cuenta.id, origen="manual",
                      estado_revision="confirmado", fecha=datos.fecha, descripcion=descripcion[:255],
                      monto=datos.monto, tipo="cargo", afecta_saldo=True, **extra)


def _respuesta(salida: Movimiento, origen: Cuenta, saldo_deuda: Decimal, aplicado: Decimal) -> PagoOut:
    return PagoOut(movimiento_id=salida.id, cuenta_id=origen.id, monto=salida.monto, fecha=salida.fecha,
                   aplicado=aplicado, saldo_deuda=saldo_deuda, saldo_origen=saldos.saldo_de(origen),
                   saldo_negativo=saldos.quedo_en_negativo(origen))


def pagar_tarjeta(db: Session, usuario: Usuario, tarjeta_id: int, datos: PagoCrear) -> PagoOut:
    t = tarjetas.obtener(db, usuario, tarjeta_id)
    origen = _origen(db, usuario, datos)
    # Además de su saldo, un pago puede cubrir las mensualidades MSI del mes
    msi_mes = sum((p.monto_mensualidad for p in db.scalars(select(PlanMsi).where(
        PlanMsi.tarjeta_id == t.id, PlanMsi.estatus == "activo")).all()
        if formulas.msi_activo_en_mes(p.num_mensualidades, p.mensualidades_pagadas, 1)), CERO)
    debe = max(t.saldo_actual, CERO)
    if datos.monto > debe + msi_mes:
        raise _error("PAGO_MAYOR_QUE_SALDO",
                     f"El pago es mayor que lo que debes en esta tarjeta (${debe + msi_mes:,.2f}).", "monto")
    aplicado = min(datos.monto, debe)

    salida = _salida(origen, f"Pago a {t.nombre}", datos)
    db.add(salida)
    db.flush()
    entrada = Movimiento(usuario_id=usuario.id, cuenta_id=t.id, origen="manual", estado_revision="confirmado",
                         fecha=datos.fecha, descripcion=f"Pago desde {origen.nombre}"[:255],
                         monto=datos.monto, tipo="pago", afecta_saldo=True, aplicado=aplicado,
                         par_id=salida.id)
    db.add(entrada)
    db.flush()
    salida.par_id = entrada.id
    saldos.aplicar(db, salida)
    saldos.aplicar(db, entrada)
    confirmar(db, usuario)
    return _respuesta(salida, origen, t.saldo_actual, aplicado)


def pagar_deuda(db: Session, usuario: Usuario, deuda_id: int, datos: PagoCrear) -> PagoOut:
    d = deudas.obtener(db, usuario, deuda_id)
    origen = _origen(db, usuario, datos)
    if d.saldo_actual <= 0:
        raise ApiError(422, "DEUDA_LIQUIDADA", "Esta deuda ya está liquidada.")
    # El interés del mes (como en la proyección: tasa anual entre 12) lo cubre el primer pago del mes
    interes = CERO
    if d.tasa_anual and d.id not in saldos.pagado_a_deudas(db, usuario, *_mes(datos.fecha)):
        interes = fechas.a_centavos(d.saldo_actual * d.tasa_anual / Decimal("1200"))
    if datos.monto > d.saldo_actual + interes:
        raise _error("PAGO_MAYOR_QUE_SALDO",
                     f"El pago es mayor que lo que debes (${d.saldo_actual + interes:,.2f}).", "monto")
    aplicado = min(datos.monto - interes, d.saldo_actual)

    salida = _salida(origen, f"Pago de {d.nombre}", datos, deuda_id=d.id, aplicado=aplicado)
    db.add(salida)
    saldos.aplicar(db, salida)
    d.saldo_actual = d.saldo_actual - aplicado
    saldos.estado_de_deuda(d)
    confirmar(db, usuario)
    return _respuesta(salida, origen, d.saldo_actual, aplicado)
