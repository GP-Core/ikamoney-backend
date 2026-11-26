"""Respuesta de POST /estados-cuenta/extraer (T17 §4, versión del 09/10/2026).

T17 define estas llaves en camelCase. Un dato que no viene en el PDF va como null: no se inventa,
no se pone 0 y no se omite la llave.
"""
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from app.core.config import settings
from app.schemas.base import Dia, Dinero, Entrada, Tasa


class _Camel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class TarjetaExtraidaOut(_Camel):
    banco: Optional[str]
    limite_credito: Optional[Dinero]
    saldo_actual: Optional[Dinero]
    tasa_anual: Optional[Dinero]        # en porcentaje: 45.5 = 45.5 %
    pago_minimo: Optional[Dinero]
    pago_no_intereses: Optional[Dinero]     # pago para no generar intereses (estado_cuenta, T18)
    dia_corte: Optional[Dia]            # día del mes, no fecha completa
    dia_limite_pago: Optional[Dia]


class MsiExtraidoOut(_Camel):
    descripcion: str
    monto_total: Optional[Dinero]
    meses: Optional[int]
    mensualidades_pagadas: Optional[int]


class MovimientoExtraidoOut(_Camel):
    fecha: date
    concepto: str
    monto: Dinero


class CupoOut(BaseModel):
    """Lecturas con IA gratis de un usuario (H-04). snake_case, como el resto de la API."""
    limite: int
    usados: int
    restantes: int


class EstadoCuentaExtraidoOut(_Camel):
    tarjeta: TarjetaExtraidaOut
    msi: list[MsiExtraidoOut]
    movimientos: list[MovimientoExtraidoOut]


# ---------------------------------------------------------------- POST /estados-cuenta/confirmar
# Lo que el usuario revisó. Mismo camelCase que /extraer y que PayloadConfirmar del frontend. Los montos
# no tienen CHECK en la base (van cifrados): toda su validación vive aquí.
class _CamelEntrada(Entrada):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class DestinoConfirmar(_CamelEntrada):
    tipo: Literal["existente", "nueva"]
    tarjeta_id: Optional[int] = Field(default=None, ge=1)
    nombre: Optional[str] = Field(default=None, min_length=1, max_length=60)

    @model_validator(mode="after")
    def _segun_tipo(self):
        if self.tipo == "existente" and self.tarjeta_id is None:
            raise ValueError("Falta tarjetaId.")
        if self.tipo == "nueva" and self.nombre is None:
            raise ValueError("Falta el nombre de la tarjeta nueva.")
        return self


class TarjetaConfirmar(_CamelEntrada):
    banco: Optional[str] = Field(default=None, max_length=60)
    limite_credito: Optional[Dinero] = Field(default=None, ge=0)
    saldo_actual: Optional[Dinero] = Field(default=None, ge=0)
    tasa_anual: Optional[Tasa] = Field(default=None, ge=0, le=Decimal("999.99"))
    pago_minimo: Optional[Dinero] = Field(default=None, ge=0)
    pago_no_intereses: Optional[Dinero] = Field(default=None, ge=0)
    dia_corte: Optional[Dia] = None
    dia_limite_pago: Optional[Dia] = None


class MovimientoOriginal(_CamelEntrada):
    """Lo que leyó la IA, antes de que el usuario lo corrigiera."""
    fecha: date
    concepto: str = Field(min_length=1, max_length=255)
    monto: Dinero = Field(gt=0)


class MovimientoConfirmar(_CamelEntrada):
    fecha: date
    concepto: str = Field(min_length=1, max_length=255)
    monto: Dinero = Field(gt=0)
    origen: Literal["extraido", "manual"]
    editado_por_usuario: bool = False
    original: Optional[MovimientoOriginal] = None

    @model_validator(mode="after")
    def _original_solo_si_es_extraido(self):
        if self.origen == "manual" and self.original is not None:
            raise ValueError("Un movimiento capturado a mano no tiene original.")
        return self


class MsiConfirmar(_CamelEntrada):
    descripcion: str = Field(min_length=1, max_length=120)
    monto_total: Dinero = Field(gt=0)
    meses: int = Field(ge=2, le=settings.max_mensualidades)
    mensualidades_pagadas: int = Field(default=0, ge=0)
    fecha_compra: Optional[date] = None
    origen: Literal["extraido", "manual"] = "extraido"
    editado_por_usuario: bool = False


class ConfirmarEntrada(_CamelEntrada):
    clave_confirmacion: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")   # UUID que genera el frontend
    destino: DestinoConfirmar
    fecha_corte: date                                    # completa: /extraer solo da el día
    tarjeta: TarjetaConfirmar = Field(default_factory=TarjetaConfirmar)
    movimientos: list[MovimientoConfirmar] = Field(default_factory=list, max_length=500)
    msi: list[MsiConfirmar] = Field(default_factory=list, max_length=50)


class ConfirmarOut(_Camel):
    estado_cuenta_id: int
    tarjeta_id: int
    tarjeta_nueva: bool
    planes_creados: int
    movimientos_guardados: int
    saldo_tarjeta: Dinero                 # cómo quedó la tarjeta
    pagos_despues_del_corte: Dinero       # pagos ya registrados que se descontaron del saldo del PDF
