"""Suscripción a las notificaciones push de la PWA (T50, RF-69). Solo HTTP: la lógica vive en
app/services/push_suscripciones.py. El envío lo hace la revisión de alertas (services/notificaciones)."""
from fastapi import APIRouter

from app.api.deps import Db, UsuarioActual
from app.schemas.notificaciones import SuscripcionPushBorrar, SuscripcionPushCrear
from app.services import push_suscripciones as servicio

router = APIRouter(prefix="/notificaciones", tags=["Notificaciones"])


@router.post("/suscripcion", status_code=204,
             summary="Registra este navegador para recibir notificaciones push (PushSubscription.toJSON())",
             responses={422: {"description": "DATOS_INVALIDOS: la dirección no es de un servicio de push"}})
def suscribir(datos: SuscripcionPushCrear, db: Db, usuario: UsuarioActual):
    servicio.registrar(db, usuario, datos)


@router.delete("/suscripcion", status_code=204,
               summary="Quita la suscripción de este navegador (204 siempre, aunque no existiera)")
def desuscribir(datos: SuscripcionPushBorrar, db: Db, usuario: UsuarioActual):
    servicio.quitar(db, usuario, datos)
