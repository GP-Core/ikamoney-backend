"""Acceso (T51). Solo HTTP: la lógica vive en app/services/auth.py. Va bajo /api/auth (no /api/v1)."""
from fastapi import APIRouter, BackgroundTasks, Response

from app.api.cookies import abrir_sesion, borrar_sesion
from app.api.deps import Db, IpCliente, TokenSesion, UsuarioActual
from app.schemas.auth import (LoginEntrada, MeOut, MensajeOut, RecuperarEntrada, RegistroEntrada,
                              RestablecerEntrada, SesionOut)
from app.services import auth as servicio

router = APIRouter(prefix="/auth", tags=["Acceso"])


@router.post("/registro", response_model=SesionOut, response_model_exclude_none=True, status_code=201,
             summary="Crea la cuenta y abre sesión (el token va en una cookie HttpOnly)",
             responses={409: {"description": "CORREO_YA_REGISTRADO"},
                        422: {"description": "TERMINOS_NO_ACEPTADOS o datos inválidos"},
                        429: {"description": "DEMASIADOS_INTENTOS (por IP; trae Retry-After)"}})
def registro(body: RegistroEntrada, db: Db, ip: IpCliente, response: Response):
    return abrir_sesion(response, servicio.registrar(db, body, ip))


@router.post("/login", response_model=SesionOut, response_model_exclude_none=True,
             summary="Abre sesión (el token va en una cookie HttpOnly)",
             responses={401: {"description": "CREDENCIALES_INVALIDAS (igual exista o no el correo)"},
                        429: {"description": "DEMASIADOS_INTENTOS: 5 fallos por correo en 15 min (trae Retry-After)"}})
def login(body: LoginEntrada, db: Db, ip: IpCliente, response: Response):
    return abrir_sesion(response, servicio.iniciar_sesion(db, body, ip))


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
