"""Actividad reciente del usuario: eventos que el worker guardó en MongoDB (ver app/core/eventos.py)."""
from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.deps import UsuarioActual
from app.core import mongo

router = APIRouter(prefix="/actividad", tags=["Actividad"])


class EventoOut(BaseModel):
    id: str
    tipo: str
    descripcion: str
    fecha: str                 # ISO 8601 en UTC
    datos: dict[str, str] = {}


class ActividadOut(BaseModel):
    disponible: bool           # False si el servidor no tiene MongoDB configurado
    eventos: list[EventoOut]


@router.get("", response_model=ActividadOut,
            summary="Últimos eventos del usuario (bitácora en MongoDB, alimentada por la cola RabbitMQ)")
def listar(usuario: UsuarioActual, limite: int = Query(30, ge=1, le=100)):
    coleccion = mongo.coleccion_eventos()
    if coleccion is None:
        return ActividadOut(disponible=False, eventos=[])
    try:
        cursor = coleccion.find({"usuario_id": usuario.id}).sort("fecha", -1).limit(limite)
        eventos = [EventoOut(id=str(d["_id"]), tipo=d.get("tipo", ""), descripcion=d.get("descripcion", ""),
                             fecha=d.get("fecha", ""),
                             datos={k: str(v) for k, v in (d.get("datos") or {}).items()})
                   for d in cursor]
    except Exception:   # noqa: BLE001 - Mongo caído: la pantalla muestra "no disponible", no un 500
        return ActividadOut(disponible=False, eventos=[])
    return ActividadOut(disponible=True, eventos=eventos)
