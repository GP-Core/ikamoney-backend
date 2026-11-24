"""Foto mensual de las cifras del usuario (tabla resumen_mensual de T18).

Una fila por usuario y mes. El mes en curso se mantiene al día en cada escritura (`recalcular`) y en la
revisión diaria; al cambiar de mes la fila anterior ya no se toca, así que el historial no se recalcula
hacia atrás. Los montos van en DECIMAL, sin cifrar (a diferencia de `ingreso` y `gasto`, que se cifran desde el 22-nov-2026; ver docs/CIFRADO.md).

El CHECK de `schema.sql` (periodo = primer día del mes) no está aquí: el servicio siempre guarda el día 1.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import Date, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.comunes import Dinero, Id, Marcas, Tasa, fk


class ResumenMensual(Base, Marcas):
    __tablename__ = "resumen_mensual"
    __table_args__ = (UniqueConstraint("usuario_id", "periodo", name="uq_resumen_mensual_usuario_periodo"),)
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = fk("usuario.id")
    periodo: Mapped[date] = mapped_column(Date, nullable=False)                  # primer día del mes
    total_ingresos: Mapped[Decimal] = mapped_column(Dinero, nullable=False)
    total_gastos: Mapped[Decimal] = mapped_column(Dinero, nullable=False)        # fijos + variables
    total_mensualidades_msi: Mapped[Decimal] = mapped_column(Dinero, nullable=False)
    total_deuda: Mapped[Decimal] = mapped_column(Dinero, nullable=False)         # tarjetas + deudas
    utilizacion_credito: Mapped[Decimal] = mapped_column(Tasa, nullable=False)   # % del límite usado
