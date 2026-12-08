"""Cliente de MongoDB (Atlas) para la bitácora de eventos. Sin MONGO_URL, `coleccion_eventos()` es None."""
from __future__ import annotations

from functools import cache

from app.core.config import settings


@cache
def _cliente():
    from pymongo import MongoClient   # solo se importa si hay Mongo configurado

    return MongoClient(settings.mongo_url, serverSelectionTimeoutMS=5000, appname="ikamoney-api")


def coleccion_eventos():
    if not settings.mongo_url:
        return None
    coleccion = _cliente()[settings.mongo_db]["eventos"]
    return coleccion


def crear_indices() -> None:
    coleccion = coleccion_eventos()
    if coleccion is None:
        return
    coleccion.create_index([("usuario_id", 1), ("fecha", -1)], name="usuario_fecha")
    # Los eventos se borran solos a los 180 días (índice TTL sobre `creado_en`, que es un datetime).
    coleccion.create_index("creado_en", expireAfterSeconds=180 * 24 * 3600, name="ttl_180_dias")
