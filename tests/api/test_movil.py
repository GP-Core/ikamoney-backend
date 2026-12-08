"""App Android (proyecto integrador): token en el cuerpo, login con Google, eventos y actividad."""
import json

import httpx
import pytest

from app.core import eventos
from app.core.config import settings
from app.services import auth as servicio_auth
from app import worker_eventos

REGISTRO = {"nombre": "Ana Movil", "correo": "ana@movil.com", "contrasena": "Segura123",
            "acepta_terminos": True}
MOVIL = {"X-Cliente": "movil"}


# ------------------------------------------------------------------ token en el cuerpo

def test_registro_movil_devuelve_token_y_sirve_como_bearer(client):
    r = client.post("/api/auth/registro", json=REGISTRO, headers=MOVIL)
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    assert token and r.json()["token_type"] == "bearer"
    assert "set-cookie" not in r.headers          # la app no usa cookies
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["correo"] == "ana@movil.com"


def test_login_web_sigue_sin_token_en_el_cuerpo(client):
    client.post("/api/auth/registro", json=REGISTRO)
    r = client.post("/api/auth/login", json={"correo": REGISTRO["correo"], "contrasena": REGISTRO["contrasena"]})
    assert r.status_code == 200
    assert "access_token" not in r.json()
    assert "set-cookie" in r.headers


def test_login_movil_devuelve_token(client):
    client.post("/api/auth/registro", json=REGISTRO)
    r = client.post("/api/auth/login", headers=MOVIL,
                    json={"correo": REGISTRO["correo"], "contrasena": REGISTRO["contrasena"]})
    assert r.status_code == 200 and r.json()["access_token"]


# ------------------------------------------------------------------ Google

class _Resp:
    def __init__(self, status, datos):
        self.status_code, self._datos = status, datos

    def json(self):
        return self._datos


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(settings, "google_client_ids", "web-id.apps.googleusercontent.com")
    respuesta = {"aud": "web-id.apps.googleusercontent.com", "iss": "https://accounts.google.com",
                 "email": "Luis@Gmail.com", "email_verified": "true", "name": "Luis Pérez"}
    estado = {"status": 200, "datos": respuesta}
    monkeypatch.setattr(servicio_auth.httpx, "get", lambda *a, **k: _Resp(estado["status"], estado["datos"]))
    return estado


TOKEN_G = {"id_token": "x" * 40}


def test_google_crea_cuenta_y_luego_reutiliza(client, google):
    r = client.post("/api/auth/google", json=TOKEN_G, headers=MOVIL)
    assert r.status_code == 200, r.text
    assert r.json()["usuario"]["correo"] == "luis@gmail.com"
    assert r.json()["usuario"]["nombre"] == "Luis Pérez"
    uid = r.json()["usuario"]["id"]
    r2 = client.post("/api/auth/google", json=TOKEN_G, headers=MOVIL)
    assert r2.json()["usuario"]["id"] == uid


def test_google_vincula_cuenta_existente_por_correo(client, google):
    creado = client.post("/api/auth/registro", json={**REGISTRO, "correo": "luis@gmail.com"}).json()
    r = client.post("/api/auth/google", json=TOKEN_G, headers=MOVIL)
    assert r.json()["usuario"]["id"] == creado["usuario"]["id"]


@pytest.mark.parametrize("cambio", [{"aud": "otra-app"}, {"email_verified": "false"},
                                    {"iss": "https://malo.com"}])
def test_google_rechaza_tokens_ajenos(client, google, cambio):
    google["datos"] = {**google["datos"], **cambio}
    r = client.post("/api/auth/google", json=TOKEN_G, headers=MOVIL)
    assert r.status_code == 401 and r.json()["codigo"] == "GOOGLE_TOKEN_INVALIDO"


def test_google_token_vencido(client, google):
    google["status"] = 400
    assert client.post("/api/auth/google", json=TOKEN_G).status_code == 401


def test_google_sin_configurar(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_ids", "")
    r = client.post("/api/auth/google", json=TOKEN_G)
    assert r.status_code == 503 and r.json()["codigo"] == "GOOGLE_NO_CONFIGURADO"


def test_google_sin_red(client, google, monkeypatch):
    def caido(*a, **k):
        raise httpx.ConnectError("sin red")
    monkeypatch.setattr(servicio_auth.httpx, "get", caido)
    assert client.post("/api/auth/google", json=TOKEN_G).status_code == 503


# ------------------------------------------------------------------ eventos

@pytest.mark.parametrize("metodo,ruta,tipo", [
    ("POST", "/api/v1/tarjetas", "tarjeta.creado"),
    ("DELETE", "/api/v1/deudas/3", "deuda.eliminado"),
    ("POST", "/api/v1/tarjetas/4/pagos", "pago.registrado"),
    ("POST", "/api/v1/movimientos/gasto-2/ocurrencias", "movimiento.ocurrencia"),
    ("POST", "/api/v1/cuentas/1/movimientos", "movimiento_cuenta.creado"),
    ("PATCH", "/api/v1/alertas/9", "alerta.leida"),
    ("PUT", "/api/v1/alertas/configuracion", "alerta.editado"),
])
def test_tipo_de_ruta(metodo, ruta, tipo):
    assert eventos.tipo_de_ruta(metodo, ruta) == tipo


def test_escritura_publica_evento_con_usuario(client, h, usuario1, monkeypatch):
    publicados = []
    monkeypatch.setattr(settings, "rabbitmq_url", "amqp://falso")
    monkeypatch.setattr(eventos, "_ejecutor", type("E", (), {"submit": lambda self, f, ev: publicados.append(ev)})())
    from tests.conftest import TARJETA
    r = client.post("/api/v1/tarjetas", json=TARJETA, headers=h)
    assert r.status_code == 201
    client.get("/api/v1/tarjetas", headers=h)            # una lectura no publica
    client.post("/api/v1/tarjetas", json={}, headers=h)  # un 422 tampoco
    assert len(publicados) == 1
    ev = publicados[0]
    assert ev["tipo"] == "tarjeta.creado" and ev["usuario_id"] == usuario1[0]
    assert "limite_credito" not in json.dumps(ev)        # sin montos ni datos sensibles


def test_sin_rabbitmq_no_publica(client, h, monkeypatch):
    monkeypatch.setattr(settings, "rabbitmq_url", "")
    llamado = []
    monkeypatch.setattr(eventos, "_ejecutor", type("E", (), {"submit": lambda self, *a: llamado.append(1)})())
    from tests.conftest import TARJETA
    client.post("/api/v1/tarjetas", json=TARJETA, headers=h)
    assert llamado == []


def test_worker_convierte_mensaje():
    doc = worker_eventos.procesar(json.dumps(eventos.construir("pago.registrado", 7, {"ruta": "x"})).encode())
    assert doc["usuario_id"] == 7 and doc["descripcion"] == "Registraste un pago"
    assert worker_eventos.procesar(b"no es json") is None


# ------------------------------------------------------------------ actividad

def test_actividad_sin_mongo(client, h, monkeypatch):
    monkeypatch.setattr(settings, "mongo_url", "")
    r = client.get("/api/v1/actividad", headers=h)
    assert r.status_code == 200 and r.json() == {"disponible": False, "eventos": []}


def test_actividad_lee_de_mongo(client, h, usuario1, monkeypatch):
    docs = [{"_id": "a1", "tipo": "tarjeta.creado", "descripcion": "Registraste una tarjeta",
             "fecha": "2026-03-15T10:00:00+00:00", "usuario_id": usuario1[0], "datos": {"recurso_id": 3}}]
    filtros = []

    class Cursor(list):
        def sort(self, *a):
            return self

        def limit(self, n):
            return Cursor(self[:n])

    class Coleccion:
        def find(self, filtro):
            filtros.append(filtro)
            return Cursor(docs)

    from app.core import mongo
    monkeypatch.setattr(mongo, "coleccion_eventos", lambda: Coleccion())
    r = client.get("/api/v1/actividad", headers=h)
    assert r.json()["disponible"] is True
    assert r.json()["eventos"][0]["descripcion"] == "Registraste una tarjeta"
    assert r.json()["eventos"][0]["datos"] == {"recurso_id": "3"}
    assert filtros == [{"usuario_id": usuario1[0]}]     # solo los eventos del propio usuario


def test_actividad_exige_sesion(client):
    assert client.get("/api/v1/actividad").status_code == 401


def test_swagger_publico_en_produccion(monkeypatch):
    from app import main
    monkeypatch.setattr(settings, "entorno", "produccion")
    monkeypatch.setattr(settings, "docs_publicos", True)
    assert main._opciones_docs() == {}
    monkeypatch.setattr(settings, "docs_publicos", False)
    assert main._opciones_docs()["docs_url"] is None
