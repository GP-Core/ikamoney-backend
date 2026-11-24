"""Envío de alertas fuera de la app (T50): correo y push de la PWA.

Reglas:
  * Solo se envía lo que el usuario dejó activo en su configuración (canal_correo, canal_push).
  * Una alerta se marca como avisada si salió por al menos un canal; un canal que falla no impide el otro.
  * El push lleva siempre el mismo texto fijo, sin títulos ni montos: se lee en la pantalla bloqueada.
  * Una alerta se avisa una sola vez (`notificada_en`); lo que falla se reintenta en la revisión diaria
    mientras no pasen `ventana_aviso_horas` desde que se disparó.
  * Un fallo del proveedor nunca rompe la escritura del usuario ni la revisión de los demás.
  * Un solo correo por revisión, con todas las alertas nuevas.
  * Sin saldos en ningún texto (IC-07): ver plantillas.py.
"""
import logging
from datetime import timedelta
from functools import lru_cache
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Alerta, Usuario
from app.services.alertas_reglas import reglas_vigentes
from app.services.notificaciones import plantillas
from app.services.notificaciones.base import (ClienteCorreo, ClientePush, ErrorEnvio, ErrorPush,
                                               SuscripcionVencida)

__all__ = ["ClienteCorreo", "ClientePush", "ErrorEnvio", "ErrorPush", "SuscripcionVencida", "cliente_correo",
           "cliente_push", "enviar_pendientes", "enviar_recuperacion", "enviar_cambio_contrasena"]
log = logging.getLogger(__name__)


@lru_cache
def cliente_correo() -> Optional[ClienteCorreo]:
    """Cliente compartido, o None si no hay llave configurada (entonces no se envía nada)."""
    if not settings.correo_api_key or not settings.correo_remitente:
        return None
    from app.services.notificaciones.brevo import BrevoCliente
    return BrevoCliente(api_key=settings.correo_api_key, remitente=settings.correo_remitente,
                        nombre_remitente=settings.correo_remitente_nombre, url=settings.correo_url,
                        timeout_s=settings.correo_timeout_s)


@lru_cache
def cliente_push() -> Optional[ClientePush]:
    """Cliente compartido, o None si faltan las llaves VAPID (entonces no se envía push)."""
    if not settings.vapid_privada or not settings.vapid_contacto:
        return None
    from app.services.notificaciones.webpush import WebPushCliente
    return WebPushCliente(llave_privada=settings.vapid_privada, contacto=settings.vapid_contacto,
                          timeout_s=settings.push_timeout_s)


def _carga_push(cuantas: int) -> dict:
    """Texto fijo (IC-07): ni el nombre de la tarjeta ni cifras en la pantalla bloqueada."""
    texto = "Tienes un aviso nuevo en IkaMoney." if cuantas == 1 else f"Tienes {cuantas} avisos nuevos en IkaMoney."
    return {"titulo": "IkaMoney", "cuerpo": texto, "url": "/alertas"}


def _enviar_correo(usuario: Usuario, lista: list[Alerta], cliente: ClienteCorreo) -> bool:
    try:
        enlace = f"{settings.frontend_url.rstrip('/')}/alertas"
        asunto, texto, html = plantillas.armar(usuario.nombre, lista, enlace)
        cliente.enviar(usuario.correo, asunto, texto, html)
        return True
    except ErrorEnvio as error:
        log.warning("No se pudo enviar el correo de alertas del usuario %s: %s", usuario.id, error)
    except Exception:   # noqa: BLE001
        log.exception("Falló el envío de alertas del usuario %s", usuario.id)
    return False


def _enviar_push(db: Session, usuario: Usuario, cuantas: int, cliente: ClientePush) -> bool:
    """Manda el aviso a cada dispositivo del usuario. Borra las suscripciones que el servicio da por vencidas."""
    from app.services import push_suscripciones
    salio = False
    for sub in push_suscripciones.del_usuario(db, usuario):
        try:
            cliente.enviar(sub.endpoint, sub.p256dh, sub.auth, _carga_push(cuantas))
            salio = True
        except SuscripcionVencida:
            db.delete(sub)
        except ErrorPush as error:
            log.warning("No se pudo enviar el push del usuario %s: %s", usuario.id, error)
        except Exception:   # noqa: BLE001
            log.exception("Falló el push del usuario %s", usuario.id)
    return salio


def pendientes(db: Session, usuario: Usuario) -> list[Alerta]:
    from app.services import alertas
    desde = alertas.ahora() - timedelta(hours=reglas_vigentes().ventana_aviso_horas)
    return list(db.scalars(select(Alerta).where(
        Alerta.usuario_id == usuario.id, Alerta.estado == "activa",
        Alerta.notificada_en.is_(None), Alerta.disparada_en >= desde)
        .order_by(Alerta.disparada_en, Alerta.id)))


def enviar_pendientes(db: Session, usuario: Usuario) -> int:
    """Avisa por correo y por push las alertas activas sin avisar. Devuelve cuántas alertas se avisaron.

    Hace commit al marcarlas. No lanza: cualquier falla se registra (sin contenido) y se reintenta
    en la siguiente revisión diaria.
    """
    try:
        from app.services import alertas
        config = alertas.config_efectiva(db, usuario)
        correo = cliente_correo() if config.canal_correo else None
        push = cliente_push() if config.canal_push else None
        if correo is None and push is None:
            return 0
        lista = pendientes(db, usuario)
        if not lista:
            return 0
        salio = False
        if correo is not None:
            salio = _enviar_correo(usuario, lista, correo) or salio
        if push is not None:
            salio = _enviar_push(db, usuario, len(lista), push) or salio
        if not salio:
            db.commit()   # solo las suscripciones vencidas que se hayan borrado
            return 0
        momento = alertas.ahora()
        for a in lista:
            a.notificada_en = momento
        db.commit()
        return len(lista)
    except Exception:   # noqa: BLE001 — avisar es secundario: no debe romper lo que lo disparó
        db.rollback()
        log.exception("Falló el envío de alertas del usuario %s", usuario.id)
    return 0


def _enviar_transaccional(usuario_id: int, correo: str, contenido: tuple[str, str, str], motivo: str) -> bool:
    """Un correo que no es alerta (recuperación de contraseña). No lanza y no registra el destinatario
    ni el contenido: solo el id del usuario y el motivo."""
    cliente = cliente_correo()
    if cliente is None:
        log.warning("Sin proveedor de correo configurado: no se envió el correo de %s (usuario %s)",
                    motivo, usuario_id)
        return False
    try:
        cliente.enviar(correo, *contenido)
        return True
    except ErrorEnvio as error:
        log.warning("No se pudo enviar el correo de %s (usuario %s): %s", motivo, usuario_id, error)
    except Exception:   # noqa: BLE001 — corre en segundo plano: no debe romper nada
        log.exception("Falló el correo de %s (usuario %s)", motivo, usuario_id)
    return False


def enviar_recuperacion(usuario_id: int, correo: str, nombre: str, enlace: str) -> bool:
    """Correo con el enlace para restablecer la contraseña (RF-04). Se llama en segundo plano."""
    return _enviar_transaccional(
        usuario_id, correo, plantillas.armar_recuperacion(nombre, enlace, settings.recuperacion_minutos),
        "recuperación de contraseña")


def enviar_cambio_contrasena(usuario_id: int, correo: str, nombre: str) -> bool:
    """Aviso de que la contraseña cambió. Se llama en segundo plano."""
    return _enviar_transaccional(usuario_id, correo, plantillas.armar_cambio_contrasena(nombre),
                                 "cambio de contraseña")
