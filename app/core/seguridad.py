"""Token JWT (T17 §3): el usuario sale del token; nunca del cuerpo ni de la URL.

El módulo /auth (T51) emite los tokens con settings.jwt_secret (campo `sub` = id del usuario);
usuario_actual los valida. Los tokens de recuperación de contraseña llevan `uso` y no sirven de sesión.
"""
import hashlib
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import JWT_SECRET_MIN_CARACTERES, JWT_SECRET_POR_DEFECTO, settings
from app.core.database import get_db
from app.core.errores import ApiError
from app.models import SesionCorte, TokenRevocado, Usuario

log = logging.getLogger(__name__)
# Claims que todo JWT propio debe traer: sin `exp` un token valdría para siempre.
_CLAIMS_OBLIGATORIOS = {"require": ["exp", "iat", "sub"]}

_bearer = HTTPBearer(auto_error=False)  # auto_error=False => respondemos 401 con nuestro formato
_hasher = PasswordHasher()  # Argon2id con los parámetros por defecto de argon2-cffi
# Cada hash reserva 64 MiB: sin tope, ráfagas de logins (pool de ~40 hilos) pedirían unos 2.5 GB de golpe.
_cupo_hash = threading.BoundedSemaphore(4)


def hash_contrasena(contrasena: str) -> str:
    """Hash Argon2id para guardar en usuario.contrasena_hash. Nunca se guarda la contraseña."""
    with _cupo_hash:
        return _hasher.hash(contrasena)


def verificar_contrasena(contrasena: str, hash_guardado: str) -> bool:
    """True si la contraseña corresponde al hash. Un hash que no es Argon2 (p. ej. el "x" de los
    usuarios de prueba) no coincide con ninguna contraseña."""
    try:
        with _cupo_hash:
            return _hasher.verify(hash_guardado, contrasena)
    except (VerificationError, InvalidHashError):
        return False


def necesita_rehash(hash_guardado: str) -> bool:
    """True si el hash se hizo con parámetros más débiles que los vigentes: hay que volver a hashear al
    iniciar sesión (única vez que se tiene la contraseña en claro)."""
    try:
        return _hasher.check_needs_rehash(hash_guardado)
    except (VerificationError, InvalidHashError):
        return False


def verificar_secreto() -> None:
    """H-01: la API no arranca con una llave de firma pública o corta, ni con el enlace de prueba de la
    recuperación de contraseña activo en producción (devolvería el enlace a cualquiera)."""
    if settings.jwt_secret == JWT_SECRET_POR_DEFECTO or len(settings.jwt_secret) < JWT_SECRET_MIN_CARACTERES:
        raise RuntimeError(
            f"JWT_SECRET debe ser una cadena propia, larga y aleatoria (mínimo {JWT_SECRET_MIN_CARACTERES} "
            'caracteres). Genérala con: python -c "import secrets; print(secrets.token_urlsafe(48))"')
    if settings.es_produccion and settings.recuperacion_enlace_prueba:
        raise RuntimeError("RECUPERACION_ENLACE_PRUEBA=true solo se permite con ENTORNO=desarrollo.")
    if settings.es_produccion and not (settings.correo_api_key and settings.correo_remitente):
        log.warning("Sin CORREO_API_KEY y CORREO_REMITENTE no se envía el correo de recuperación de "
                    "contraseña (RF-04): nadie podrá recuperar su cuenta.")


def nombre_cookie_sesion() -> str:
    """En producción lleva el prefijo __Host-: el navegador solo la acepta con Secure, Path=/ y sin Domain,
    así que ni un subdominio ni una conexión http pueden plantarla."""
    return "__Host-ikamoney_sesion" if settings.es_produccion else "ikamoney_sesion"


def crear_token(usuario_id: int, horas: int | None = None, version: int = 0) -> str:
    """JWT de sesión. `version` (claim `sv`) es la de sesion_corte del usuario al emitirlo: si después sube
    (restablecer contraseña), este token deja de servir."""
    ahora = datetime.now(timezone.utc)
    exp = ahora + timedelta(hours=horas or settings.jwt_horas)
    return jwt.encode({"sub": str(usuario_id), "iat": ahora, "exp": exp, "jti": uuid.uuid4().hex, "sv": version},
                      settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decodificar_sesion(token: str, verificar_exp: bool = True) -> dict:
    """Claims de un JWT de sesión con firma válida. Lanza PyJWTError o ValueError si no sirve. Con
    verificar_exp=False acepta uno vencido (solo para el logout, que no tiene nada que negar)."""
    opciones = {**_CLAIMS_OBLIGATORIOS, "verify_exp": verificar_exp}
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm], options=opciones)
    if "uso" in payload:   # token de recuperación: no es una sesión
        raise ValueError("token de recuperación")
    return payload


def segundos_restantes(token: str) -> int:
    """Segundos de vida que le quedan a un token ya validado (para que el frontend programe el cierre)."""
    exp = int(decodificar_sesion(token, verificar_exp=False)["exp"])
    return max(0, exp - int(datetime.now(timezone.utc).timestamp()))


def huella_contrasena(hash_guardado: str) -> str:
    """Resumen corto del hash vigente: al cambiar la contraseña deja de coincidir (enlace de un solo uso)."""
    return hashlib.sha256(hash_guardado.encode()).hexdigest()[:16]


def crear_token_recuperacion(usuario: Usuario) -> str:
    """JWT de recuperación (vence en settings.recuperacion_minutos). No sirve como sesión."""
    ahora = datetime.now(timezone.utc)
    exp = ahora + timedelta(minutes=settings.recuperacion_minutos)
    return jwt.encode({"sub": str(usuario.id), "uso": "recuperacion", "iat": ahora,
                       "huella": huella_contrasena(usuario.contrasena_hash), "exp": exp},
                      settings.jwt_secret, algorithm=settings.jwt_algorithm)


def leer_token_recuperacion(token: str) -> tuple[int, str] | None:
    """(usuario_id, huella) si el token es de recuperación y vigente; si no, None."""
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                             options=_CLAIMS_OBLIGATORIOS)
        if payload.get("uso") != "recuperacion":
            return None
        return int(payload["sub"]), str(payload["huella"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def token_de_la_peticion(request: Request,
                         cred: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str | None:
    """Un `Authorization: Bearer` explícito (scripts, pruebas) pesa más que la cookie que el navegador
    manda sola: el navegador de la app nunca lo envía, así que no hay ambigüedad."""
    if cred is not None:
        return cred.credentials
    return request.cookies.get(nombre_cookie_sesion())


def usuario_actual(token: str | None = Depends(token_de_la_peticion),
                   db: Session = Depends(get_db)) -> Usuario:
    if not token:
        raise ApiError(401, "NO_AUTENTICADO", "Inicia sesión para continuar.")
    invalido = ApiError(401, "TOKEN_INVALIDO", "La sesión venció o no es válida.")
    try:
        payload = decodificar_sesion(token)
        usuario_id, jti, version = int(payload["sub"]), str(payload["jti"]), int(payload.get("sv", 0))
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise invalido
    usuario = db.get(Usuario, usuario_id)
    if usuario is None or db.get(TokenRevocado, jti) is not None:   # logout de este token
        raise invalido
    corte = db.get(SesionCorte, usuario_id)
    if corte is not None and version < corte.version:               # se restableció la contraseña
        raise invalido
    return usuario
