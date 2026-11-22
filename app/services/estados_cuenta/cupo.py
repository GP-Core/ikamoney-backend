"""Cupo de lecturas de estados de cuenta con IA por usuario (H-04).

Cada lectura gasta cuota de Gemini, así que cada usuario tiene `IA_EXTRACCIONES_GRATIS` (5) en total.
Solo se descuentan las que terminan bien: se reserva el lugar justo antes de llamar a la IA y se libera
si algo falla. Una reserva `en_curso` de más de `RESERVA_VIGENTE` deja de contar, para que una caída del
proceso a la mitad no deje el lugar ocupado para siempre.

La reserva toma un bloqueo de la fila del usuario (`SELECT ... FOR UPDATE`, que SQLite ignora): dos
subidas al mismo tiempo no pueden pasar las dos con un solo lugar libre.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errores import ApiError
from app.models import ExtraccionIa, Usuario
from app.schemas.estado_cuenta import CupoOut

RESERVA_VIGENTE = timedelta(minutes=2)


def _ahora() -> datetime:
    return datetime.now(ZoneInfo(settings.zona_horaria)).replace(tzinfo=None)


def _usadas(db: Session, usuario: Usuario) -> int:
    corte = _ahora() - RESERVA_VIGENTE
    return db.scalar(
        select(func.count()).select_from(ExtraccionIa)
        .where(ExtraccionIa.usuario_id == usuario.id,
               or_(ExtraccionIa.estado == "exitosa", ExtraccionIa.reservada_en > corte))) or 0


def cupo(db: Session, usuario: Usuario) -> CupoOut:
    limite = settings.ia_extracciones_gratis
    usados = min(_usadas(db, usuario), limite)
    return CupoOut(limite=limite, usados=usados, restantes=limite - usados)


def agotado() -> ApiError:
    return ApiError(403, "CUPO_AGOTADO", f"Ya usaste tus {settings.ia_extracciones_gratis} lecturas "
                    "automáticas gratis. Puedes capturar los datos a mano.")


def exigir_lugar(db: Session, usuario: Usuario) -> None:
    """403 si ya no quedan lecturas. Revisión rápida, antes de procesar el PDF."""
    if cupo(db, usuario).restantes <= 0:
        raise agotado()


def reservar(db: Session, usuario: Usuario) -> ExtraccionIa:
    """Aparta una lectura (en_curso) con el usuario bloqueado, para que dos subidas no se pasen del cupo."""
    db.scalar(select(Usuario.id).where(Usuario.id == usuario.id).with_for_update())
    if _usadas(db, usuario) >= settings.ia_extracciones_gratis:
        db.rollback()   # suelta el bloqueo
        raise agotado()
    fila = ExtraccionIa(usuario_id=usuario.id, estado="en_curso", reservada_en=_ahora())
    db.add(fila)
    db.commit()
    return fila


def confirmar_uso(db: Session, fila: ExtraccionIa) -> None:
    fila.estado = "exitosa"
    db.commit()


def liberar(db: Session, fila: ExtraccionIa) -> None:
    """La lectura falló: el lugar no se gasta. Nunca debe tapar el error original."""
    try:
        db.rollback()
        db.delete(fila)
        db.commit()
    except Exception:   # noqa: BLE001
        db.rollback()
