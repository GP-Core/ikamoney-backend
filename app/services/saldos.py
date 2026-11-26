"""El efecto real de un movimiento sobre los saldos (docs/SALDOS.md).

Todo lo que mueve un saldo pasa por aquí: así editar o borrar deshace exactamente lo que se hizo.
Solo cuentan los movimientos con `afecta_saldo`; los anteriores a esta función y las líneas de un
estado de cuenta no cambian nada.
"""
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Cuenta, Deuda, Gasto, Ingreso, Movimiento, Tarjeta, Usuario

CERO = Decimal("0.00")
# En una tarjeta, lo que sube lo que se debe; el pago lo baja. La mensualidad MSI ya está contada
# en el pendiente de MSI, así que no cambia el saldo.
SUBE_DEUDA = frozenset({"cargo", "interes", "comision"})


def cambio_de_saldo(es_credito: bool, tipo: str, monto: Decimal,
                    aplicado: Optional[Decimal] = None) -> Decimal:
    """Cuánto cambia el saldo de la cuenta (en crédito, lo que se debe). Función pura."""
    if es_credito:
        if tipo in SUBE_DEUDA:
            return monto
        if tipo == "pago":
            return -(monto if aplicado is None else aplicado)
        return CERO
    if tipo == "abono":
        return monto
    return -monto if tipo == "cargo" else CERO


def bloquear_cuenta(db: Session, cuenta_id: int) -> Cuenta:
    """La cuenta con su fila bloqueada hasta el commit: dos registros a la vez no se pisan el saldo."""
    db.flush()
    return db.scalar(select(Cuenta).where(Cuenta.id == cuenta_id)
                     .with_for_update().execution_options(populate_existing=True))


def _mover(db: Session, m: Movimiento, signo: int) -> None:
    if not m.afecta_saldo or m.estado_revision == "descartado":
        return
    cuenta = bloquear_cuenta(db, m.cuenta_id)
    es_credito = cuenta.tipo == "credito"
    cambio = signo * cambio_de_saldo(es_credito, m.tipo, m.monto, m.aplicado)
    if es_credito:
        cuenta.saldo_actual = cuenta.saldo_actual + cambio
    else:
        cuenta.saldo_disponible = (cuenta.saldo_disponible or CERO) + cambio


def aplicar(db: Session, m: Movimiento) -> None:
    _mover(db, m, 1)


def revertir(db: Session, m: Movimiento) -> None:
    _mover(db, m, -1)


def saldo_de(cuenta: Cuenta) -> Decimal:
    if cuenta.tipo == "credito":
        return cuenta.saldo_actual
    return cuenta.saldo_disponible or CERO


def quedo_en_negativo(cuenta: Cuenta) -> bool:
    """Solo tiene sentido avisarlo donde hay dinero: una tarjeta con saldo negativo está a favor."""
    return cuenta.tipo != "credito" and saldo_de(cuenta) < 0


def estado_de_deuda(d: Deuda) -> None:
    d.estatus = "liquidada" if d.saldo_actual <= 0 else "activa"


# ------------------------------------------------------------ ligas con ingresos y gastos
def movimientos_de(db: Session, tipo: str, registro_id: int) -> list[Movimiento]:
    columna = Movimiento.gasto_id if tipo == "gasto" else Movimiento.ingreso_id
    return list(db.scalars(select(Movimiento).where(columna == registro_id)
                           .order_by(Movimiento.id)).all())


def registro_ligado(db: Session, m: Movimiento):
    """('gasto' | 'ingreso', registro) del movimiento, o (None, None)."""
    if m.gasto_id is not None:
        return "gasto", db.get(Gasto, m.gasto_id)
    if m.ingreso_id is not None:
        return "ingreso", db.get(Ingreso, m.ingreso_id)
    return None, None


def ocurrencias_pagadas(db: Session, usuario: Usuario, primero: date,
                        ultimo: date) -> dict[tuple[str, int, date], Movimiento]:
    """Repeticiones ya registradas en una cuenta, por (tipo, id del registro, fecha que cubren)."""
    filas = db.scalars(select(Movimiento).where(
        Movimiento.usuario_id == usuario.id, Movimiento.ocurrencia >= primero,
        Movimiento.ocurrencia <= ultimo)).all()
    salida = {}
    for m in filas:
        if m.gasto_id is not None:
            salida["gasto", m.gasto_id, m.ocurrencia] = m
        elif m.ingreso_id is not None:
            salida["ingreso", m.ingreso_id, m.ocurrencia] = m
    return salida


# ------------------------------------------------------------ pagos del mes
def _del_mes(db: Session, usuario: Usuario, primero: date, ultimo: date, *filtros) -> list[Movimiento]:
    return list(db.scalars(select(Movimiento).where(
        Movimiento.usuario_id == usuario.id, Movimiento.afecta_saldo.is_(True),
        Movimiento.fecha >= primero, Movimiento.fecha <= ultimo, *filtros)).all())


def pagado_a_tarjetas(db: Session, usuario: Usuario, primero: date, ultimo: date) -> dict[int, Decimal]:
    """Cuánto bajó lo que se debe en cada tarjeta por pagos registrados en el periodo."""
    salida: dict[int, Decimal] = {}
    credito = select(Tarjeta.id).where(Tarjeta.usuario_id == usuario.id)
    for m in _del_mes(db, usuario, primero, ultimo, Movimiento.tipo == "pago",
                      Movimiento.cuenta_id.in_(credito)):
        salida[m.cuenta_id] = salida.get(m.cuenta_id, CERO) + (m.monto if m.aplicado is None else m.aplicado)
    return salida


def pagado_a_deudas(db: Session, usuario: Usuario, primero: date, ultimo: date) -> dict[int, Decimal]:
    """Cuánto dinero se pagó a cada préstamo en el periodo (incluye intereses)."""
    salida: dict[int, Decimal] = {}
    for m in _del_mes(db, usuario, primero, ultimo, Movimiento.deuda_id.is_not(None)):
        salida[m.deuda_id] = salida.get(m.deuda_id, CERO) + m.monto
    return salida
