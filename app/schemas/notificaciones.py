"""Esquemas de las suscripciones push (T50, RF-69).

El servidor manda un POST a la dirección (`endpoint`) que le dé el cliente. Para que un usuario no pueda
apuntarlo a un servicio interno o ajeno (SSRF), solo se aceptan direcciones https de los servicios de push
de los navegadores. El formato (`endpoint` y `keys.p256dh`/`keys.auth`) es el de `PushSubscription.toJSON()`.
"""
import re
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from app.schemas.base import Entrada

# Servicios de push de Chrome/Edge/Opera, Firefox, Safari y Windows. Cada entrada es el host exacto o,
# si empieza con punto, cualquier subdominio.
HOSTS_PUSH = ("fcm.googleapis.com", "web.push.apple.com", ".push.apple.com",
              ".push.services.mozilla.com", ".notify.windows.com")
_BASE64URL = re.compile(r"^[A-Za-z0-9_\-]+={0,2}$")


def endpoint_permitido(url: str) -> bool:
    try:
        partes = urlsplit(url)
        host = (partes.hostname or "").lower()
        puerto = partes.port
    except ValueError:   # puerto o corchetes mal formados
        return False
    if partes.scheme != "https" or partes.username or partes.password or not host:
        return False
    if puerto not in (None, 443):
        return False
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in HOSTS_PUSH)


class LlavesPush(Entrada):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)

    @field_validator("p256dh", "auth")
    @classmethod
    def _base64url(cls, v: str) -> str:
        if not _BASE64URL.match(v):
            raise ValueError("No es una llave válida.")
        return v


class SuscripcionPushCrear(Entrada):
    endpoint: str = Field(min_length=20, max_length=500)
    keys: LlavesPush
    # toJSON() trae también expirationTime (casi siempre null): se acepta y se ignora
    expirationTime: float | None = None

    @field_validator("endpoint")
    @classmethod
    def _servicio_de_push(cls, v: str) -> str:
        if not endpoint_permitido(v):
            raise ValueError("La dirección no es de un servicio de notificaciones del navegador.")
        return v


class SuscripcionPushBorrar(Entrada):
    endpoint: str = Field(min_length=1, max_length=500)
