"""Pagos de una tarjeta o un préstamo desde una cuenta con dinero (docs/SALDOS.md)."""
from datetime import date

from pydantic import BaseModel, Field

from app.schemas.base import Dinero, Entrada


class PagoCrear(Entrada):
    monto: Dinero = Field(gt=0)
    fecha: date
    desde_cuenta_id: int = Field(ge=1)       # débito, ahorro, efectivo o monedero


class PagoOut(BaseModel):
    movimiento_id: int                       # el movimiento en la cuenta de origen
    cuenta_id: int                           # la cuenta de origen: para deshacer, se elimina el movimiento
    monto: Dinero
    fecha: date
    aplicado: Dinero                         # cuánto bajó lo que se debe
    saldo_deuda: Dinero
    saldo_origen: Dinero
    saldo_negativo: bool
