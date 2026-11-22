"""Revocación de sesiones (H-08). Los JWT siguen sin estado; estas dos tablas solo guardan lo que se cierra.

* `token_revocado`: el `jti` de cada token cerrado con logout, hasta que vence (después no hace falta).
* `sesion_corte`: una versión por usuario. Al restablecer la contraseña sube, y los tokens con una versión
  menor (claim `sv`) dejan de servir: se cierran todas las sesiones abiertas de golpe.
"""
from datetime import datetime

from sqlalchemy import CHAR, DateTime, ForeignKey, Index, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.comunes import Id, Marcas, fk


class TokenRevocado(Base, Marcas):
    __tablename__ = "token_revocado"
    __table_args__ = (Index("ix_token_revocado_expira", "expira_en"),)
    jti: Mapped[str] = mapped_column(CHAR(32), primary_key=True)
    usuario_id: Mapped[int] = fk("usuario.id")
    expira_en: Mapped[datetime] = mapped_column(DateTime, nullable=False)   # UTC, sin zona


class SesionCorte(Base, Marcas):
    __tablename__ = "sesion_corte"
    usuario_id: Mapped[int] = mapped_column(Id, ForeignKey("usuario.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
