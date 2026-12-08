"""Registro, inicio de sesión y recuperación de contraseña (T51).

Se confirma con `db.commit()` y no con `comunes.confirmar()`: recalcular() guardaría un score
de un usuario sin datos (mismo motivo que en services/cuenta.py).
"""
from collections.abc import Callable
from datetime import datetime, timezone
from functools import cache

import secrets

import httpx
import jwt
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import limites
from app.core.config import settings
from app.core.errores import ApiError, campo_error
from app.core.seguridad import (crear_token, crear_token_recuperacion, hash_contrasena,
                                decodificar_sesion, huella_contrasena, leer_token_recuperacion,
                                necesita_rehash, segundos_restantes, verificar_contrasena)
from app.models import SesionCorte, TokenRevocado, Usuario
from app.services import notificaciones
from app.schemas.auth import (GoogleEntrada, LoginEntrada, MeOut, MensajeOut, RecuperarEntrada, RegistroEntrada,
                              RestablecerEntrada, SesionOut)

MENSAJE_RECUPERACION = "Si el correo está registrado, te enviamos un enlace para restablecer tu contraseña."


@cache
def _hash_senuelo() -> str:
    # Para que un correo inexistente tarde lo mismo que uno existente con contraseña incorrecta.
    return hash_contrasena("senuelo-sin-usuario")


def _sesion(db: Session, usuario: Usuario) -> SesionOut:
    corte = db.get(SesionCorte, usuario.id)   # el token nace con la versión vigente de sesiones
    token = crear_token(usuario.id, version=corte.version if corte is not None else 0)
    return SesionOut(access_token=token, expira_en=settings.jwt_horas * 3600, usuario=usuario)


def _ahora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)   # UTC sin zona, como las columnas DATETIME


def _por_correo(db: Session, correo: str) -> Usuario | None:
    return db.scalar(select(Usuario).where(Usuario.correo == correo))


def _correo_repetido() -> ApiError:
    return ApiError(409, "CORREO_YA_REGISTRADO", "Ya existe una cuenta con ese correo.",
                    [campo_error("correo", "Ya está registrado.")])


def registrar(db: Session, datos: RegistroEntrada, ip: str | None = None) -> SesionOut:
    if ip:
        limites.consumir(limites.REGISTRO_IP, ip)   # cuenta cada intento, no solo los fallidos
    if not datos.acepta_terminos:
        raise ApiError(422, "TERMINOS_NO_ACEPTADOS",
                       "Debes aceptar el aviso de privacidad y los términos de uso.",
                       [campo_error("acepta_terminos", "Debes aceptar para crear la cuenta.")])
    if _por_correo(db, datos.correo) is not None:
        raise _correo_repetido()
    usuario = Usuario(nombre=datos.nombre, correo=datos.correo,
                      contrasena_hash=hash_contrasena(datos.contrasena), moneda="MXN")
    db.add(usuario)
    try:
        db.commit()
    except IntegrityError:   # dos registros simultáneos con el mismo correo
        db.rollback()
        raise _correo_repetido()
    db.refresh(usuario)
    return _sesion(db, usuario)


def iniciar_sesion(db: Session, datos: LoginEntrada, ip: str | None = None) -> SesionOut:
    # El bloqueo se revisa ANTES de verificar: así el intento número 6 no prueba la contraseña, ni siquiera
    # si es la correcta. La clave es el correo escrito, exista o no la cuenta, para no revelar cuáles existen.
    limites.exigir_libre(limites.LOGIN_CORREO, datos.correo)
    if ip:
        limites.exigir_libre(limites.LOGIN_IP, ip)
    usuario = _por_correo(db, datos.correo)
    hash_guardado = usuario.contrasena_hash if usuario else _hash_senuelo()
    valida = verificar_contrasena(datos.contrasena, hash_guardado)
    if usuario is None or not valida:
        limites.fallo(limites.LOGIN_CORREO, datos.correo)
        if ip:
            limites.fallo(limites.LOGIN_IP, ip)
        # Mismo error exista o no el correo (REQ-CU-04).
        raise ApiError(401, "CREDENCIALES_INVALIDAS", "Correo o contraseña incorrectos.")
    limites.limpiar(limites.LOGIN_CORREO, datos.correo)
    if necesita_rehash(usuario.contrasena_hash):   # parámetros de Argon2 más débiles que los vigentes
        usuario.contrasena_hash = hash_contrasena(datos.contrasena)
        db.commit()
    return _sesion(db, usuario)


_EMISORES_GOOGLE = {"accounts.google.com", "https://accounts.google.com"}


def _validar_token_google(id_token: str) -> dict:
    """Pregunta a Google si el ID token es auténtico (firma, vigencia) y revisa que sea para esta app (aud),
    que lo emitió Google (iss) y que el correo esté verificado. Devuelve los datos del token."""
    if not settings.google_client_ids_list:
        raise ApiError(503, "GOOGLE_NO_CONFIGURADO", "El inicio de sesión con Google no está disponible.")
    invalido = ApiError(401, "GOOGLE_TOKEN_INVALIDO", "No se pudo validar tu cuenta de Google. Intenta de nuevo.")
    try:
        r = httpx.get(settings.google_tokeninfo_url, params={"id_token": id_token},
                      timeout=settings.google_timeout_s)
    except httpx.HTTPError:
        raise ApiError(503, "GOOGLE_NO_DISPONIBLE", "Google no respondió. Intenta de nuevo en un momento.")
    if r.status_code != 200:
        raise invalido
    datos = r.json()
    if (datos.get("aud") not in settings.google_client_ids_list or datos.get("iss") not in _EMISORES_GOOGLE
            or str(datos.get("email_verified")).lower() != "true" or not datos.get("email")):
        raise invalido
    return datos


def iniciar_con_google(db: Session, datos: GoogleEntrada, ip: str | None = None) -> tuple[SesionOut, bool]:
    """Inicia sesión con Google. Si el correo no tiene cuenta, la crea (con una contraseña aleatoria que nadie
    conoce: después puede fijar una con "Olvidé mi contraseña"). Devuelve la sesión y si la cuenta es nueva."""
    if ip:
        limites.exigir_libre(limites.LOGIN_IP, ip)
    google = _validar_token_google(datos.id_token)
    correo = str(google["email"]).strip().lower()
    usuario = _por_correo(db, correo)
    if usuario is not None:
        return _sesion(db, usuario), False
    if not datos.acepta_terminos:
        raise ApiError(422, "TERMINOS_NO_ACEPTADOS",
                       "Debes aceptar el aviso de privacidad y los términos de uso.")
    nombre = (str(google.get("name") or correo.split("@")[0]).strip() or "Usuario")[:100]
    if len(nombre) < 2:
        nombre = "Usuario"
    usuario = Usuario(nombre=nombre, correo=correo,
                      contrasena_hash=hash_contrasena(secrets.token_urlsafe(32)), moneda="MXN")
    db.add(usuario)
    try:
        db.commit()
    except IntegrityError:   # se registró al mismo tiempo por otra vía
        db.rollback()
        usuario = _por_correo(db, correo)
        if usuario is None:
            raise _correo_repetido()
        return _sesion(db, usuario), False
    db.refresh(usuario)
    return _sesion(db, usuario), True


# El token va en el fragmento (#), no en la query: el fragmento no llega a ningún servidor, así que no
# queda en registros de acceso ni sale en el encabezado Referer.
def _enlace_recuperacion(token: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}/restablecer-contrasena#token={token}"


def solicitar_recuperacion(db: Session, datos: RecuperarEntrada,
                           programar: Callable[..., object] | None = None,
                           ip: str | None = None) -> MensajeOut:
    """Responde siempre lo mismo. El correo sale con `programar` (tarea en segundo plano de la ruta), después
    de responder: así tarda igual exista o no la cuenta y no se puede averiguar quién está registrado."""
    if ip:
        limites.consumir(limites.RECUPERAR_IP, ip)
    respuesta = MensajeOut(mensaje=MENSAJE_RECUPERACION)
    # Tope de correos por cuenta: con el tope alcanzado la respuesta es la misma 200 pero no sale nada. No se
    # responde 429 (revelaría que el correo existe) ni se cuentan las solicitudes bloqueadas (un atacante no
    # podría mantener bloqueada la recuperación de su víctima). Cuenta exista o no el correo.
    if limites.bloqueo(limites.RECUPERAR_CORREO, datos.correo):
        return respuesta
    limites.fallo(limites.RECUPERAR_CORREO, datos.correo)
    usuario = _por_correo(db, datos.correo)
    if usuario is None:
        return respuesta
    enlace = _enlace_recuperacion(crear_token_recuperacion(usuario))
    if settings.recuperacion_enlace_prueba:   # solo desarrollo: verificar_secreto() lo impide en producción
        respuesta.enlace_prueba = enlace
    if programar is not None:
        programar(notificaciones.enviar_recuperacion, usuario.id, usuario.correo, usuario.nombre, enlace)
    return respuesta


def restablecer(db: Session, datos: RestablecerEntrada,
                programar: Callable[..., object] | None = None, ip: str | None = None) -> None:
    if ip:
        limites.consumir(limites.RESTABLECER_IP, ip)
    invalido = ApiError(400, "ENLACE_INVALIDO", "El enlace no es válido o ya expiró.")
    leido = leer_token_recuperacion(datos.token)
    if leido is None:
        raise invalido
    usuario_id, huella = leido
    usuario = db.get(Usuario, usuario_id)
    if usuario is None or huella != huella_contrasena(usuario.contrasena_hash):
        raise invalido
    usuario.contrasena_hash = hash_contrasena(datos.contrasena)   # la huella cambia: enlace de un solo uso
    corte = db.get(SesionCorte, usuario.id)   # sube la versión: se cierran todas las sesiones abiertas (H-08)
    if corte is None:
        db.add(SesionCorte(usuario_id=usuario.id, version=1))
    else:
        corte.version += 1
    db.commit()
    limites.limpiar(limites.LOGIN_CORREO, usuario.correo)   # quien recupera su cuenta no se queda bloqueado
    if programar is not None:
        programar(notificaciones.enviar_cambio_contrasena, usuario.id, usuario.correo, usuario.nombre)


def cerrar_sesion(db: Session, token: str | None) -> None:
    """Revoca el token de esta sesión: su jti queda en la lista negra hasta que el token venza. Nunca falla:
    sin token, con uno inválido o ya vencido no hay nada que revocar (el cierre siempre es 204)."""
    if not token:
        return
    try:
        payload = decodificar_sesion(token, verificar_exp=False)
        usuario_id, jti = int(payload["sub"]), str(payload["jti"])
        vence = datetime.fromtimestamp(int(payload["exp"]), timezone.utc).replace(tzinfo=None)
    except (jwt.PyJWTError, KeyError, ValueError, TypeError, OverflowError, OSError):
        return
    ahora = _ahora()
    try:
        db.execute(delete(TokenRevocado).where(TokenRevocado.expira_en < ahora))   # limpia los ya vencidos
        if vence > ahora and db.get(Usuario, usuario_id) is not None and db.get(TokenRevocado, jti) is None:
            db.add(TokenRevocado(jti=jti, usuario_id=usuario_id, expira_en=vence))
        db.commit()
    except IntegrityError:   # dos cierres simultáneos del mismo token: ya quedó revocado
        db.rollback()


def perfil(usuario: Usuario, token: str) -> MeOut:
    """Datos públicos del usuario y cuánto le queda a la sesión (el frontend programa el cierre con eso)."""
    return MeOut(id=usuario.id, nombre=usuario.nombre, correo=usuario.correo, moneda=usuario.moneda,
                 expira_en=segundos_restantes(token))
