"""Carga y extracción de estados de cuenta (T31). Solo HTTP: la lógica vive en
app/services/estados_cuenta/."""
from typing import Optional

from fastapi import APIRouter, File, Response, UploadFile

from app.api.deps import ClienteIADep, Db, UsuarioActual
from app.schemas.estado_cuenta import (ConfirmarEntrada, ConfirmarOut, CupoOut,
                                       EstadoCuentaExtraidoOut)
from app.services import estados_cuenta as servicio
from app.services.estados_cuenta import confirmacion, cupo

router = APIRouter(prefix="/estados-cuenta", tags=["Estados de cuenta"])


@router.get("/cupo", response_model=CupoOut,
            summary="Lecturas con IA gratis que le quedan al usuario (H-04)")
def obtener_cupo(db: Db, usuario: UsuarioActual):
    return cupo.cupo(db, usuario)


@router.post("/extraer", response_model=EstadoCuentaExtraidoOut,
             summary="Lee un estado de cuenta en PDF con IA y devuelve sus datos, sin guardar nada")
def extraer(db: Db, usuario: UsuarioActual, cliente: ClienteIADep,
            archivo: Optional[UploadFile] = File(None, description="Estado de cuenta en PDF, máximo 10 MB")):
    return servicio.extraer(db, usuario, archivo.file if archivo else None,
                            archivo.content_type if archivo else None, cliente)


@router.post("/confirmar", response_model=ConfirmarOut, status_code=201,
             summary="Guarda en una sola transacción lo que el usuario revisó de un estado de cuenta")
def confirmar(db: Db, usuario: UsuarioActual, datos: ConfirmarEntrada, response: Response):
    resultado, creado = confirmacion.confirmar_estado(db, usuario, datos)
    if not creado:
        response.status_code = 200   # la misma clave ya estaba guardada: no se creó nada
    return resultado
