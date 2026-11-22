"""Dependencias comunes de los routers, con alias para mantener las firmas cortas."""
from typing import Annotated

from fastapi import Depends, Path, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.seguridad import token_de_la_peticion, usuario_actual
from app.models import Usuario
from app.services.ia import ClienteIA, obtener_cliente_ia

def _ip_cliente(request: Request) -> str:
    """IP que ve la API. Con --proxy-headers (producción) uvicorn la toma de X-Forwarded-For, que pone Caddy."""
    return request.client.host if request.client else "desconocida"


MAX_ID = 2**63 - 1   # BIGINT: un id mayor no puede existir y la base lo rechazaría con un 500
IdRuta = Annotated[int, Path(ge=1, le=MAX_ID)]   # id de la URL, con tope (H-05)
Db = Annotated[Session, Depends(get_db)]
IpCliente = Annotated[str, Depends(_ip_cliente)]
UsuarioActual = Annotated[Usuario, Depends(usuario_actual)]
TokenSesion = Annotated[str | None, Depends(token_de_la_peticion)]   # el de la cookie o el Bearer
ClienteIADep = Annotated[ClienteIA, Depends(obtener_cliente_ia)]  # las pruebas lo sustituyen
