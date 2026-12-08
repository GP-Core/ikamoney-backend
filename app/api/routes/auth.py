"""Acceso (T51). Solo HTTP: la lógica vive en app/services/auth.py. Va bajo /api/auth (no /api/v1)."""
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header, Response

from app.api.cookies import abrir_sesion, borrar_sesion, es_cliente_movil
from app.api.deps import Db, IpCliente, TokenSesion, UsuarioActual
from app.core import eventos
from app.schemas.auth import (GoogleEntrada, LoginEntrada, MeOut, MensajeOut, RecuperarEntrada, RegistroEntrada,
                              RestablecerEntrada, SesionOut)
from app.services import auth as servicio

router = APIRouter(prefix="/auth", tags=["Acceso"])

# La app Android manda "X-Cliente: movil" para recibir el token en el cuerpo (no tiene cookies).
Cliente = Annotated[str | None, Header(alias="X-Cliente", description="'movil' en la app Android")]


@router.post("/registro", response_model=SesionOut, response_model_exclude_none=True, status_code=201,
             summary="Crea la cuenta y abre sesión (el token va en una cookie HttpOnly)",
             responses={409: {"description": "CORREO_YA_REGISTRADO"},
                        422: {"description": "TERMINOS_NO_ACEPTADOS o datos inválidos"},
                        429: {"description": "DEMASIADOS_INTENTOS (por IP; trae Retry-After)"}})
def registro(body: RegistroEntrada, db: Db, ip: IpCliente, response: Response, cliente: Cliente = None):
    sesion = servicio.registrar(db, body, ip)
    eventos.publicar("cuenta.registrada", sesion.usuario.id, {"metodo": "correo"})
    return abrir_sesion(response, sesion, es_cliente_movil(cliente))


@router.post("/login", response_model=SesionOut, response_model_exclude_none=True,
             summary="Abre sesión (el token va en una cookie HttpOnly)",
             responses={401: {"description": "CREDENCIALES_INVALIDAS (igual exista o no el correo)"},
                        429: {"description": "DEMASIADOS_INTENTOS: 5 fallos por correo en 15 min (trae Retry-After)"}})
def login(body: LoginEntrada, db: Db, ip: IpCliente, response: Response, cliente: Cliente = None):
    sesion = servicio.iniciar_sesion(db, body, ip)
    eventos.publicar("sesion.iniciada", sesion.usuario.id,
                     {"metodo": "correo", "cliente": "movil" if es_cliente_movil(cliente) else "web"})
    return abrir_sesion(response, sesion, es_cliente_movil(cliente))


@router.post("/google", response_model=SesionOut, response_model_exclude_none=True,
             summary="Abre sesión con Google (ID token de Credential Manager / Google Identity Services)",
             responses={401: {"description": "GOOGLE_TOKEN_INVALIDO"},
                        503: {"description": "GOOGLE_NO_CONFIGURADO (falta GOOGLE_CLIENT_IDS)"}})
def google(body: GoogleEntrada, db: Db, ip: IpCliente, response: Response, cliente: Cliente = None):
    sesion, nuevo = servicio.iniciar_con_google(db, body, ip)
    eventos.publicar("cuenta.registrada" if nuevo else "sesion.iniciada", sesion.usuario.id,
                     {"metodo": "google", "cliente": "movil" if es_cliente_movil(cliente) else "web"})
    return abrir_sesion(response, sesion, es_cliente_movil(cliente))


@router.get("/me", response_model=MeOut, summary="Usuario de la sesión y segundos que le quedan (la valida)")
def me(usuario: UsuarioActual, token: TokenSesion):
    return servicio.perfil(usuario, token)


@router.post("/logout", status_code=204,
             summary="Cierra sesión: revoca el token y borra la cookie (204 siempre, aunque no haya sesión)")
def logout(db: Db, token: TokenSesion, response: Response):
    servicio.cerrar_sesion(db, token)
    borrar_sesion(response)


@router.post("/recuperar-contrasena", response_model=MensajeOut, response_model_exclude_none=True,
             summary="Solicita el enlace de recuperación (misma respuesta exista o no el correo)")
def recuperar(body: RecuperarEntrada, db: Db, tareas: BackgroundTasks, ip: IpCliente):
    return servicio.solicitar_recuperacion(db, body, tareas.add_task, ip)


@router.post("/restablecer-contrasena", status_code=204,
             summary="Cambia la contraseña con el token de recuperación",
             responses={400: {"description": "ENLACE_INVALIDO"},
                        429: {"description": "DEMASIADOS_INTENTOS (por IP; trae Retry-After)"}})
def restablecer(body: RestablecerEntrada, db: Db, tareas: BackgroundTasks, ip: IpCliente):
    servicio.restablecer(db, body, tareas.add_task, ip)
