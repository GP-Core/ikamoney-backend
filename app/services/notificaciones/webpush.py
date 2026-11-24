"""Cliente de push con Web Push (VAPID) sobre `pywebpush`. Es el único módulo que lo conoce.

El mensaje viaja cifrado de extremo a extremo con las llaves de cada suscripción. `pywebpush` se importa
al primer uso, igual que Brevo: sin llaves VAPID este módulo ni se carga. Para cambiar de librería, otra
clase que cumpla `ClientePush`.
"""
import json
from typing import Callable, Optional

from app.services.notificaciones.base import ErrorPush, SuscripcionVencida

TTL_S = 24 * 3600   # si el dispositivo está apagado, el aviso se descarta después de un día
CODIGOS_VENCIDA = (404, 410)


class WebPushCliente:
    def __init__(self, llave_privada: str, contacto: str, timeout_s: float,
                 enviar_fn: Optional[Callable] = None):
        self._privada, self._contacto, self._timeout = llave_privada, contacto, timeout_s
        self._enviar_fn = enviar_fn   # solo para sustituir la librería en pruebas, sin red

    def enviar(self, endpoint: str, p256dh: str, auth: str, carga: dict) -> None:
        if self._enviar_fn is not None:
            enviar_fn, error = self._enviar_fn, Exception
        else:
            from pywebpush import WebPushException, webpush
            enviar_fn, error = webpush, WebPushException
        try:
            enviar_fn(subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                      data=json.dumps(carga, ensure_ascii=False), vapid_private_key=self._privada,
                      vapid_claims={"sub": self._contacto}, ttl=TTL_S, timeout=self._timeout)
        except error as e:
            codigo = getattr(getattr(e, "response", None), "status_code", None)
            if codigo in CODIGOS_VENCIDA:
                raise SuscripcionVencida(f"el servicio de push respondió {codigo}") from e
            # Solo el estado o el tipo: el mensaje de la excepción podría repetir la dirección o las llaves
            raise ErrorPush(f"el servicio de push respondió {codigo}" if codigo else type(e).__name__) from e
        except Exception as e:   # noqa: BLE001 — red, DNS, llave VAPID mal formada
            raise ErrorPush(type(e).__name__) from e
