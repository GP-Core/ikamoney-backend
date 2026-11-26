"""Cuentas del usuario: débito, ahorro, efectivo, monedero… (auditoría de datos, Fase 2).

Las tarjetas de crédito también son cuentas (`tipo='credito'`, con su fila en `tarjeta`), pero se
registran, editan y borran en /tarjetas: aquí solo se listan y se consultan. El nombre del módulo va en
plural para no chocar con `services/cuenta.py`, que borra la cuenta *de usuario*.
"""
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, with_polymorphic

from app.core.errores import ApiError, campo_error
from app.models import Cuenta, Gasto, Ingreso, Movimiento, Tarjeta, Usuario
from app.schemas.cuenta_financiera import (CuentaCrear, CuentaEditar, CuentaEliminadaOut,
                                           CuentaOut)
from app.services.comunes import confirmar, obtener_del_usuario


def obtener(db: Session, usuario: Usuario, cuenta_id: int) -> Cuenta:
    """Id inexistente o de otro usuario => 404 (T17 §3). Una cuenta de crédito llega como `Tarjeta`."""
    return obtener_del_usuario(db, Cuenta, cuenta_id, usuario,
                               ApiError(404, "CUENTA_NO_ENCONTRADA", "La cuenta no existe."))


def _usar_tarjetas(campo: str | None = None) -> ApiError:
    mensaje = "Las tarjetas de crédito se administran en /tarjetas."
    return ApiError(422, "USAR_TARJETAS", mensaje, [campo_error(campo, mensaje)] if campo else [])


def a_out(c: Cuenta) -> CuentaOut:
    credito = c.tipo == "credito"
    return CuentaOut(
        id=c.id, tipo=c.tipo, nombre=c.nombre, banco=c.banco, ultimos_4=c.ultimos_4, activa=c.activa,
        saldo_disponible=None if credito else c.saldo_disponible,
        limite_credito=c.limite_credito if credito else None,
        saldo_actual=c.saldo_actual if credito else None)


def listar(db: Session, usuario: Usuario, activa: bool | None = None,
           tipo: str | None = None) -> list[CuentaOut]:
    # with_polymorphic: las columnas de `tarjeta` llegan en la misma consulta (sin una por tarjeta)
    poly = with_polymorphic(Cuenta, [Tarjeta])
    consulta = select(poly).where(poly.usuario_id == usuario.id).order_by(poly.id)
    if activa is not None:
        consulta = consulta.where(poly.activa == activa)
    if tipo is not None:
        consulta = consulta.where(poly.tipo == tipo)
    return [a_out(c) for c in db.scalars(consulta).all()]


def detalle(db: Session, usuario: Usuario, cuenta_id: int) -> CuentaOut:
    return a_out(obtener(db, usuario, cuenta_id))


def crear(db: Session, usuario: Usuario, datos: CuentaCrear) -> CuentaOut:
    if datos.tipo == "credito":
        raise _usar_tarjetas("tipo")
    c = Cuenta(usuario_id=usuario.id, **datos.model_dump())
    db.add(c)
    confirmar(db, usuario)
    return a_out(c)


def editar(db: Session, usuario: Usuario, cuenta_id: int, datos: CuentaEditar) -> CuentaOut:
    c = obtener(db, usuario, cuenta_id)
    if c.tipo == "credito":
        raise _usar_tarjetas()
    for campo, valor in datos.model_dump(exclude_unset=True).items():
        setattr(c, campo, valor)
    confirmar(db, usuario)
    return a_out(c)


def eliminar(db: Session, usuario: Usuario, cuenta_id: int) -> CuentaEliminadaOut:
    c = obtener(db, usuario, cuenta_id)
    if c.tipo == "credito":
        raise _usar_tarjetas()
    n = db.scalar(select(func.count()).select_from(Movimiento).where(Movimiento.cuenta_id == c.id))
    # Los gastos e ingresos de la cuenta se quedan en Balance, ya sin cuenta
    desligados = 0
    for modelo in (Gasto, Ingreso):
        desligados += db.execute(update(modelo).where(modelo.cuenta_id == c.id, modelo.usuario_id == usuario.id)
                                 .values(cuenta_id=None)).rowcount
    db.delete(c)    # ON DELETE CASCADE borra sus movimientos
    confirmar(db, usuario)
    return CuentaEliminadaOut(id=cuenta_id, movimientos_eliminados=n or 0, gastos_desligados=desligados)
