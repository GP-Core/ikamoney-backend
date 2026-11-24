"""Suscripciones push del usuario (T50, RF-69): alta, baja y lectura. Sin HTTP ni envío."""
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import PushSuscripcion, Usuario
from app.schemas.notificaciones import SuscripcionPushBorrar, SuscripcionPushCrear

MAX_POR_USUARIO = 10   # celular, computadora, tableta… más que eso es basura acumulada: se descartan las más viejas


def registrar(db: Session, usuario: Usuario, datos: SuscripcionPushCrear) -> None:
    """Guarda la suscripción de este navegador. Si la dirección ya existía (el mismo navegador con otra
    sesión), pasa a ser de este usuario y se actualizan sus llaves: es una dirección secreta e irrepetible."""
    fila = db.scalar(select(PushSuscripcion).where(PushSuscripcion.endpoint == datos.endpoint))
    if fila is None:
        fila = PushSuscripcion(usuario_id=usuario.id, endpoint=datos.endpoint,
                               p256dh=datos.keys.p256dh, auth=datos.keys.auth)
        db.add(fila)
    else:
        fila.usuario_id, fila.p256dh, fila.auth = usuario.id, datos.keys.p256dh, datos.keys.auth
    db.flush()
    sobrantes = db.scalars(select(PushSuscripcion.id).where(PushSuscripcion.usuario_id == usuario.id)
                           .order_by(PushSuscripcion.id.desc()).offset(MAX_POR_USUARIO)).all()
    if sobrantes:
        db.execute(delete(PushSuscripcion).where(PushSuscripcion.id.in_(sobrantes)))
    db.commit()   # no cambia datos financieros: no hace falta recalcular


def quitar(db: Session, usuario: Usuario, datos: SuscripcionPushBorrar) -> None:
    """Baja idempotente: solo toca suscripciones propias y no avisa si no existía."""
    db.execute(delete(PushSuscripcion).where(PushSuscripcion.usuario_id == usuario.id,
                                             PushSuscripcion.endpoint == datos.endpoint))
    db.commit()


def del_usuario(db: Session, usuario: Usuario) -> list[PushSuscripcion]:
    return list(db.scalars(select(PushSuscripcion).where(PushSuscripcion.usuario_id == usuario.id)
                           .order_by(PushSuscripcion.id)))
