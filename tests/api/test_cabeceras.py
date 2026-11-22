"""Cabeceras de seguridad y exposición de /docs (H-03, H-07)."""
import pytest

from app import main
from app.core.config import settings


@pytest.mark.parametrize("metodo,ruta,esperado", [
    ("GET", "/api/auth/me", 401),                  # error de autenticación
    ("POST", "/api/auth/login", 422),              # error de validación
    ("GET", "/api/v1/ruta-que-no-existe", 404),
])
def test_las_respuestas_de_la_api_no_se_guardan_en_cache(client, metodo, ruta, esperado):
    r = client.request(metodo, ruta, json={} if metodo == "POST" else None)
    assert r.status_code == esperado
    assert r.headers["cache-control"] == "no-store"


def test_una_respuesta_con_datos_tampoco_se_guarda(client, h):
    r = client.get("/api/v1/tarjetas", headers=h)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"


def test_el_rechazo_por_origen_tambien_lleva_no_store(client):
    r = client.post("/api/auth/login", json={}, headers={"Origin": "https://malicioso.example"})
    assert r.status_code == 403 and r.headers["cache-control"] == "no-store"


def test_en_desarrollo_hay_documentacion(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_en_produccion_no_se_publica_la_documentacion(monkeypatch):
    monkeypatch.setattr(settings, "entorno", "produccion")
    assert main._opciones_docs() == {"docs_url": None, "redoc_url": None, "openapi_url": None}


def test_en_desarrollo_las_opciones_de_docs_quedan_por_defecto(monkeypatch):
    monkeypatch.setattr(settings, "entorno", "desarrollo")
    assert main._opciones_docs() == {}


def test_una_app_de_produccion_responde_404_en_docs(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(settings, "entorno", "produccion")
    app_prod = FastAPI(title="x", **main._opciones_docs())
    c = TestClient(app_prod)
    assert [c.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 404]
