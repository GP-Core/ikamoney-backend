"""Lecturas de estados de cuenta con IA que ha usado cada usuario (T31, H-04).

Solo cuenta cuántas veces se llamó a Gemini: no guarda nada del PDF ni de lo extraído (RN-08).
Una fila `en_curso` es una lectura reservada que aún no termina; si el proceso se cae a la mitad,
deja de contar pasado un par de minutos (ver services/estados_cuenta/cupo.py).
"""
from datetime import datetime

from sqlalchemy import DateTime, Enum, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.comunes import Id, Marcas, fk


class ExtraccionIa(Base, Marcas):
    __tablename__ = "extraccion_ia"
    __table_args__ = (Index("ix_extraccion_ia_usuario", "usuario_id"),)
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = fk("usuario.id")
    estado: Mapped[str] = mapped_column(
        Enum("en_curso", "exitosa", name="extraccion_estado"), nullable=False, default="en_curso")
    reservada_en: Mapped[datetime] = mapped_column(DateTime, nullable=False)   # hora de México
