"""Esquemas de /movimientos: ingresos y gastos (T17 §4.2)."""
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.base import Dinero, Edicion, Entrada


Frecuencia = Literal["unico", "semanal", "quincenal", "mensual", "anual"]


TipoMov = Literal["ingreso", "gasto"]


Clase = Literal["fijo", "variable"]


class MovimientoCrear(Entrada):
    tipo: TipoMov
    concepto: str = Field(min_length=1, max_length=120)
    monto: Dinero = Field(gt=0)
    frecuencia: Frecuencia = "unico"
    fecha: date                                  # en 'unico' es la fecha del movimiento
    fecha_fin: Optional[date] = None
    categoria_id: Optional[int] = Field(default=None, ge=1)   # obligatoria si es gasto
    clase: Optional[Clase] = None                              # obligatoria si es gasto
    activo: bool = True
    # Con qué cuenta se paga o dónde se recibe. Sin cuenta no se mueve ningún saldo
    cuenta_id: Optional[int] = Field(default=None, ge=1)


class MovimientoEditar(Edicion):
    """PUT parcial. El tipo (ingreso/gasto) no se puede cambiar."""
    NO_NULOS = ("concepto", "monto", "frecuencia", "fecha", "activo")
    concepto: Optional[str] = Field(default=None, min_length=1, max_length=120)
    monto: Optional[Dinero] = Field(default=None, gt=0)
    frecuencia: Optional[Frecuencia] = None
    fecha: Optional[date] = None
    fecha_fin: Optional[date] = None
    categoria_id: Optional[int] = Field(default=None, ge=1)
    clase: Optional[Clase] = None
    activo: Optional[bool] = None
    cuenta_id: Optional[int] = Field(default=None, ge=1)     # null = quitar la cuenta


class MovimientoOut(BaseModel):
    id: str                                      # "ingreso-5" / "gasto-12" ("compra-8" si fue con tarjeta)
    tipo: TipoMov
    concepto: str
    monto: Dinero
    frecuencia: str
    fecha: date                                  # fecha_inicio
    fecha_fin: Optional[date]
    activo: bool
    categoria_id: Optional[int]
    categoria: Optional[str]
    clase: Optional[str]
    cuenta_id: Optional[int] = None
    cuenta_nombre: Optional[str] = None
    cuenta_tipo: Optional[str] = None
    # Solo al crear o editar: cómo quedó la cuenta
    saldo_cuenta: Optional[Dinero] = None
    saldo_negativo: bool = False
    # "compra_tarjeta": no quedó como gasto del mes, sino como compra en la tarjeta (T18)
    registrado_como: Literal["registro", "compra_tarjeta"] = "registro"


class MovimientoMesOut(MovimientoOut):
    fecha_ocurrencia: date
    # True si esta repetición ya movió el saldo de una cuenta; `monto` es entonces el real
    pagado: bool = False
    movimiento_id: Optional[int] = None
    fecha_pago: Optional[date] = None
    monto_planeado: Optional[Dinero] = None      # solo si lo pagado fue distinto de lo planeado


class TotalesOut(BaseModel):
    ingresos: Dinero
    gastos: Dinero
    gastos_fijos: Dinero
    gastos_variables: Dinero
    balance: Dinero


class ListaMesOut(BaseModel):
    mes: str
    totales: TotalesOut
    movimientos: list[MovimientoMesOut]


class MovimientoEliminadoOut(BaseModel):
    id: str
    eliminado: bool = True


class OcurrenciaCrear(Entrada):
    """"Ya lo pagué" / "Ya me cayó" de una repetición de un gasto o ingreso recurrente."""
    ocurrencia: date                                          # la fecha que se está cubriendo
    cuenta_id: Optional[int] = Field(default=None, ge=1)      # por defecto, la del registro
    monto: Optional[Dinero] = Field(default=None, gt=0)       # si fue distinto de lo planeado
    fecha: Optional[date] = None                              # cuándo se pagó (por defecto, la ocurrencia o hoy)


class OcurrenciaOut(BaseModel):
    movimiento_id: int
    ocurrencia: date
    fecha: date
    monto: Dinero
    cuenta_id: int
    cuenta_nombre: str
    saldo_cuenta: Dinero
    saldo_negativo: bool
