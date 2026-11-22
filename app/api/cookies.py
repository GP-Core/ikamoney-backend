"""Cookie de sesión (capa HTTP). El token vive en una cookie que el JavaScript no puede leer:

* HttpOnly: un script inyectado (XSS) no puede robar la sesión.
* SameSite=Strict: el navegador no la manda en peticiones que vienen de otro sitio (CSRF).
* Secure + prefijo __Host- en producción: solo por HTTPS, sin Domain, para todo el sitio.
* Sin Max-Age: es cookie de sesión del navegador. La vigencia real (24 h) la marca el `exp` del JWT.

Funciona porque el frontend llama a /api en su propio origen (proxy de Vercel en producción y de Vite en
desarrollo): una cookie entre dos sitios distintos sería "de terceros" y Safari la bloquea.
"""
from fastapi import Response

from app.core.config import settings
from app.core.seguridad import nombre_cookie_sesion
from app.schemas.auth import SesionOut


def fijar_sesion(response: Response, token: str) -> None:
    response.set_cookie(key=nombre_cookie_sesion(), value=token, httponly=True,
                        secure=settings.es_produccion, samesite="strict", path="/")


def borrar_sesion(response: Response) -> None:
    response.delete_cookie(key=nombre_cookie_sesion(), path="/", httponly=True,
                           secure=settings.es_produccion, samesite="strict")


def abrir_sesion(response: Response, sesion: SesionOut) -> SesionOut:
    """Pone la cookie y devuelve lo que se responde en el cuerpo (sin el token, salvo en la transición)."""
    if sesion.access_token:
        fijar_sesion(response, sesion.access_token)
    if settings.token_en_respuesta:
        return sesion
    return sesion.model_copy(update={"access_token": None, "token_type": None})
