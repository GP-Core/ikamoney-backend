"""Endpoints de cuentas (débito, ahorro, efectivo…) y sus movimientos. Solo HTTP: la lógica vive en
app/services/cuentas.py y app/services/movimientos_cuenta.py.

Las tarjetas de crédito aparecen aquí al listar, pero se administran en /tarjetas.
"""
from typing import Optional

from fastapi import APIRouter, Query

from app.api.deps import Db, IdRuta, UsuarioActual
from app.schemas.base import EliminadoOut
from app.schemas.cuenta_financiera import (CuentaCrear, CuentaEditar, CuentaEliminadaOut, CuentaOut,
                                           ListaMovimientosCuentaOut, MovimientoCuentaCrear,
                                           MovimientoCuentaEditar, MovimientoCuentaOut, TipoCuenta)
from app.services import cuentas as servicio
from app.services import movimientos_cuenta as movimientos

router = APIRouter(prefix="/cuentas", tags=["Cuentas"])


@router.get("", response_model=list[CuentaOut],
            summary="Todas las cuentas del usuario (incluye las tarjetas de crédito)")
def listar(db: Db, usuario: UsuarioActual,
           activa: Optional[bool] = Query(None, description="Filtra por activas/inactivas"),
           tipo: Optional[TipoCuenta] = Query(None)):
    return servicio.listar(db, usuario, activa, tipo)


@router.post("", response_model=CuentaOut, status_code=201,
             summary="Registra una cuenta que no es de crédito (las tarjetas van en /tarjetas)")
def crear(body: CuentaCrear, db: Db, usuario: UsuarioActual):
    return servicio.crear(db, usuario, body)


@router.get("/{id}", response_model=CuentaOut, summary="Detalle de una cuenta")
def detalle(id: IdRuta, db: Db, usuario: UsuarioActual):
    return servicio.detalle(db, usuario, id)


@router.put("/{id}", response_model=CuentaOut,
            summary="Edita una cuenta (solo cambia los campos enviados; el tipo no se edita)")
def editar(id: IdRuta, body: CuentaEditar, db: Db, usuario: UsuarioActual):
    return servicio.editar(db, usuario, id, body)


@router.delete("/{id}", response_model=CuentaEliminadaOut,
               summary="Elimina la cuenta y, en cascada, sus movimientos")
def eliminar(id: IdRuta, db: Db, usuario: UsuarioActual):
    return servicio.eliminar(db, usuario, id)


# ------------------------------------------------------------ movimientos
@router.get("/{id}/movimientos", response_model=ListaMovimientosCuentaOut,
            summary="Movimientos de la cuenta en un mes, con totales")
def listar_movimientos(id: IdRuta, db: Db, usuario: UsuarioActual,
                       mes: Optional[str] = Query(None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$",
                                                  description="AAAA-MM; por defecto, el mes actual"),
                       estado_cuenta_id: Optional[int] = Query(
                           None, ge=1, description="Solo las líneas de ese estado de cuenta")):
    return movimientos.listar(db, usuario, id, mes, estado_cuenta_id)


@router.post("/{id}/movimientos", response_model=MovimientoCuentaOut, status_code=201,
             summary="Registra un movimiento a mano (sin estado de cuenta)")
def crear_movimiento(id: IdRuta, body: MovimientoCuentaCrear, db: Db, usuario: UsuarioActual):
    return movimientos.crear(db, usuario, id, body)


@router.put("/{id}/movimientos/{mov_id}", response_model=MovimientoCuentaOut,
            summary="Edita un movimiento (solo cambia los campos enviados)")
def editar_movimiento(id: IdRuta, mov_id: IdRuta, body: MovimientoCuentaEditar, db: Db, usuario: UsuarioActual):
    return movimientos.editar(db, usuario, id, mov_id, body)


@router.delete("/{id}/movimientos/{mov_id}", response_model=EliminadoOut,
               summary="Elimina un movimiento")
def eliminar_movimiento(id: IdRuta, mov_id: IdRuta, db: Db, usuario: UsuarioActual):
    return movimientos.eliminar(db, usuario, id, mov_id)
