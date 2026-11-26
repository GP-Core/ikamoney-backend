"""Esquemas de /cuentas y /cuentas/{id}/movimientos.

Una cuenta es dónde vive el dinero del usuario: débito, ahorro, efectivo, monedero… Las tarjetas de
crédito también son cuentas, pero se registran y editan en /tarjetas (tienen límite, corte y pago).
El nombre `cuenta_financiera` evita confundirlo con `schemas/cuenta.py`, que borra la cuenta de usuario.
"""
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.base import Dinero, Edicion, Entrada, EliminadoOut

TipoCuenta = Literal["credito", "debito", "ahorro", "efectivo", "monedero", "otro"]
TipoMovimiento = Literal["cargo", "pago", "interes", "comision", "mensualidad_msi", "abono"]


# ------------------------------------------------------------------ cuentas
class CuentaCrear(Entrada):
    # 'credito' se acepta en el esquema solo para responder con un error claro (USAR_TARJETAS)
    tipo: TipoCuenta
    nombre: str = Field(min_length=1, max_length=60)
    banco: Optional[str] = Field(default=None, min_length=1, max_length=60)
    ultimos_4: Optional[str] = Field(default=None, pattern=r"^[0-9]{4}$")   # nunca el número completo
    saldo_disponible: Dinero = Field(default=Decimal("0.00"), ge=0)
    activa: bool = True


class CuentaEditar(Edicion):
    """El tipo no se edita: para cambiarlo se crea otra cuenta."""
    NO_NULOS = ("nombre", "saldo_disponible", "activa")
    nombre: Optional[str] = Field(default=None, min_length=1, max_length=60)
    banco: Optional[str] = Field(default=None, min_length=1, max_length=60)
    ultimos_4: Optional[str] = Field(default=None, pattern=r"^[0-9]{4}$")
    saldo_disponible: Optional[Dinero] = Field(default=None, ge=0)
    activa: Optional[bool] = None


class CuentaOut(BaseModel):
    id: int
    tipo: TipoCuenta
    nombre: str
    banco: Optional[str]
    ultimos_4: Optional[str]
    activa: bool
    saldo_disponible: Optional[Dinero]    # cuentas que no son de crédito
    limite_credito: Optional[Dinero]      # solo tipo 'credito' (el detalle completo está en /tarjetas)
    saldo_actual: Optional[Dinero]        # solo tipo 'credito': lo que se debe


class CuentaEliminadaOut(EliminadoOut):
    movimientos_eliminados: int
    gastos_desligados: int = 0            # gastos e ingresos que siguen en Balance, ya sin cuenta


# -------------------------------------------------------------- movimientos
class MovimientoCuentaCrear(Entrada):
    fecha: date
    descripcion: str = Field(min_length=1, max_length=255)
    monto: Dinero = Field(gt=0)               # siempre positivo; el signo lo da `tipo`
    tipo: TipoMovimiento
    categoria_id: Optional[int] = Field(default=None, ge=1)
    plan_msi_id: Optional[int] = Field(default=None, ge=1)   # solo con tipo 'mensualidad_msi'


class MovimientoCuentaEditar(Edicion):
    NO_NULOS = ("fecha", "descripcion", "monto", "tipo")
    fecha: Optional[date] = None
    descripcion: Optional[str] = Field(default=None, min_length=1, max_length=255)
    monto: Optional[Dinero] = Field(default=None, gt=0)
    tipo: Optional[TipoMovimiento] = None
    categoria_id: Optional[int] = Field(default=None, ge=1)
    plan_msi_id: Optional[int] = Field(default=None, ge=1)


class MovimientoCuentaOut(BaseModel):
    id: int
    cuenta_id: int
    estado_cuenta_id: Optional[int]       # solo las líneas que vinieron de un estado de cuenta
    origen: Literal["extraido", "manual"]
    estado_revision: Literal["pendiente", "confirmado", "corregido", "descartado"]
    fecha: date
    descripcion: str
    monto: Dinero
    tipo: TipoMovimiento
    categoria_id: Optional[int]
    plan_msi_id: Optional[int]
    gasto_id: Optional[int] = None
    ingreso_id: Optional[int] = None
    en_balance: bool = False              # tiene su gasto o ingreso en Balance
    es_pago: bool = False                 # pago de tarjeta o préstamo: se elimina, no se edita
    # Solo al crear o editar: cómo quedó la cuenta
    saldo_cuenta: Optional[Dinero] = None
    saldo_negativo: bool = False


class TotalesMovimientosOut(BaseModel):
    """Entradas = abono + pago; salidas = cargo, interés, comisión y mensualidad MSI.
    Lo 'descartado' no suma (T18)."""
    entradas: Dinero
    salidas: Dinero
    neto: Dinero


class ListaMovimientosCuentaOut(BaseModel):
    cuenta_id: int
    mes: Optional[str]                    # AAAA-MM; None si se filtró solo por estado de cuenta
    totales: TotalesMovimientosOut
    movimientos: list[MovimientoCuentaOut]

