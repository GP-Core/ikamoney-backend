"""Límite de intentos en /api/auth y en DELETE /v1/cuenta (H-02)."""
import pytest
from argon2 import PasswordHasher
from sqlalchemy import select

from app.core import limites
from app.core.limites import Regla
from app.models import Usuario
from app.services import notificaciones
from tests.conftest import TestSession
from tests.utilidades_correo import CorreoFalso

BASE = "/api/auth"
REGISTRO = {"nombre": "Ana Pérez", "correo": "ana@ejemplo.com", "contrasena": "Clave1234", "acepta_terminos": True}
LOGIN_OK = {"correo": "ana@ejemplo.com", "contrasena": "Clave1234"}
LOGIN_MAL = {"correo": "ana@ejemplo.com", "contrasena": "Incorrecta1"}


def _registrar(client, **cambios):
    return client.post(f"{BASE}/registro", json={**REGISTRO, **cambios})


def _login(client, cuerpo):
    return client.post(f"{BASE}/login", json=cuerpo)


@pytest.fixture
def correo(monkeypatch):
    falso = CorreoFalso()
    monkeypatch.setattr(notificaciones, "cliente_correo", lambda: falso)
    return falso


# ------------------------------------------------------------------------------------ login
def test_el_sexto_login_fallido_da_429_con_retry_after(client):
    _registrar(client)
    for _ in range(5):
        assert _login(client, LOGIN_MAL).status_code == 401
    r = _login(client, LOGIN_MAL)
    assert r.status_code == 429
    assert r.json()["codigo"] == "DEMASIADOS_INTENTOS" and "15 minutos" in r.json()["mensaje"]
    assert 0 < int(r.headers["Retry-After"]) <= 900


def test_con_el_bloqueo_activo_ni_la_contrasena_correcta_entra(client):
    _registrar(client)
    for _ in range(5):
        _login(client, LOGIN_MAL)
    assert _login(client, LOGIN_OK).status_code == 429


def test_un_correo_inexistente_se_bloquea_igual_y_con_el_mismo_cuerpo(client):
    fantasma = {"correo": "nadie@ejemplo.com", "contrasena": "Incorrecta1"}
    _registrar(client)
    for _ in range(5):
        assert _login(client, fantasma).status_code == 401
    inexistente = _login(client, fantasma)
    for _ in range(5):
        _login(client, LOGIN_MAL)
    existente = _login(client, LOGIN_MAL)
    assert inexistente.status_code == existente.status_code == 429
    assert inexistente.json() == existente.json()          # no revela cuál existe


def test_el_bloqueo_de_un_correo_no_afecta_a_otro(client):
    _registrar(client)
    _registrar(client, correo="beto@ejemplo.com")
    for _ in range(5):
        _login(client, LOGIN_MAL)
    assert _login(client, {"correo": "beto@ejemplo.com", "contrasena": "Clave1234"}).status_code == 200


def test_un_login_correcto_reinicia_el_contador(client):
    _registrar(client)
    for _ in range(4):
        _login(client, LOGIN_MAL)
    assert _login(client, LOGIN_OK).status_code == 200
    for _ in range(4):                                       # otros 4 fallos no bloquean
        assert _login(client, LOGIN_MAL).status_code == 401
    assert _login(client, LOGIN_OK).status_code == 200


def test_las_mayusculas_del_correo_no_evaden_el_limite(client):
    _registrar(client)
    for variante in ["ANA@ejemplo.com", "Ana@Ejemplo.com", " ana@ejemplo.com ", "ana@ejemplo.com", "ANA@EJEMPLO.COM"]:
        _login(client, {"correo": variante, "contrasena": "Incorrecta1"})
    assert _login(client, LOGIN_MAL).status_code == 429


def test_limite_por_ip_frena_el_rocio_de_correos(client, monkeypatch):
    monkeypatch.setattr(limites, "LOGIN_IP", Regla("login-ip", 3, 900))
    for i in range(3):
        assert _login(client, {"correo": f"u{i}@ejemplo.com", "contrasena": "Incorrecta1"}).status_code == 401
    assert _login(client, {"correo": "otro@ejemplo.com", "contrasena": "Incorrecta1"}).status_code == 429


def test_el_limite_por_ip_no_cuenta_los_logins_correctos(client, monkeypatch):
    monkeypatch.setattr(limites, "LOGIN_IP", Regla("login-ip", 3, 900))
    _registrar(client)
    for _ in range(10):
        assert _login(client, LOGIN_OK).status_code == 200


def test_correo_gigante_en_login_se_rechaza(client):
    r = _login(client, {"correo": "a" * 300 + "@ejemplo.com", "contrasena": "Clave1234"})
    assert r.status_code == 422


def test_login_correcto_vuelve_a_hashear_si_los_parametros_eran_debiles(client):
    _registrar(client)
    debil = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("Clave1234")
    with TestSession() as db:
        usuario = db.scalar(select(Usuario).where(Usuario.correo == "ana@ejemplo.com"))
        usuario.contrasena_hash = debil
        db.commit()
    assert _login(client, LOGIN_OK).status_code == 200
    with TestSession() as db:
        nuevo = db.scalar(select(Usuario).where(Usuario.correo == "ana@ejemplo.com")).contrasena_hash
    assert nuevo != debil and not PasswordHasher().check_needs_rehash(nuevo)
    assert _login(client, LOGIN_OK).status_code == 200      # y sigue sirviendo


# -------------------------------------------------------------------------------- registro
def test_registro_limitado_por_ip(client, monkeypatch):
    monkeypatch.setattr(limites, "REGISTRO_IP", Regla("registro-ip", 2, 3600))
    assert _registrar(client, correo="a1@ejemplo.com").status_code == 201
    assert _registrar(client, correo="a2@ejemplo.com").status_code == 201
    r = _registrar(client, correo="a3@ejemplo.com")
    assert r.status_code == 429 and "Retry-After" in r.headers


# --------------------------------------------------------------------------- recuperación
def _recuperar(client, correo_usuario="ana@ejemplo.com"):
    return client.post(f"{BASE}/recuperar-contrasena", json={"correo": correo_usuario})


def test_cuarta_solicitud_de_recuperacion_responde_igual_pero_no_envia(client, correo):
    _registrar(client)
    respuestas = [_recuperar(client) for _ in range(5)]
    assert {r.status_code for r in respuestas} == {200}
    assert len({r.text for r in respuestas}) == 1            # mismo cuerpo siempre
    assert len(correo.enviados) == 3                          # 3 por hora y por cuenta


def test_el_tope_de_recuperacion_cuenta_tambien_correos_inexistentes(client, correo):
    for _ in range(5):
        assert _recuperar(client, "nadie@ejemplo.com").status_code == 200
    _registrar(client, correo="nadie@ejemplo.com")
    assert _recuperar(client, "nadie@ejemplo.com").status_code == 200
    assert correo.enviados == []                              # el contador no distingue si existe


def test_recuperacion_limitada_por_ip(client, correo, monkeypatch):
    monkeypatch.setattr(limites, "RECUPERAR_IP", Regla("recuperar-ip", 2, 3600))
    assert _recuperar(client, "a@ejemplo.com").status_code == 200
    assert _recuperar(client, "b@ejemplo.com").status_code == 200
    assert _recuperar(client, "c@ejemplo.com").status_code == 429


def test_restablecer_limitado_por_ip(client, monkeypatch):
    monkeypatch.setattr(limites, "RESTABLECER_IP", Regla("restablecer-ip", 2, 900))
    cuerpo = {"token": "basura", "contrasena": "Nueva12345"}
    assert client.post(f"{BASE}/restablecer-contrasena", json=cuerpo).status_code == 400
    assert client.post(f"{BASE}/restablecer-contrasena", json=cuerpo).status_code == 400
    assert client.post(f"{BASE}/restablecer-contrasena", json=cuerpo).status_code == 429


def test_restablecer_la_contrasena_quita_el_bloqueo_del_login(client, correo):
    _registrar(client)
    for _ in range(5):
        _login(client, LOGIN_MAL)
    assert _login(client, LOGIN_OK).status_code == 429
    _recuperar(client)
    token = correo.enviados[0][2].split("#token=")[1].split()[0]
    r = client.post(f"{BASE}/restablecer-contrasena", json={"token": token, "contrasena": "Nueva12345"})
    assert r.status_code == 204
    assert _login(client, {"correo": "ana@ejemplo.com", "contrasena": "Nueva12345"}).status_code == 200


# ------------------------------------------------------------------------- borrar cuenta
def _sesion(client) -> dict:
    _registrar(client)
    return {"Authorization": f"Bearer {client.cookies.get('ikamoney_sesion')}"}


def _borrar(client, h, contrasena):
    return client.request("DELETE", "/api/v1/cuenta", json={"contrasena": contrasena}, headers=h)


def test_borrar_cuenta_se_bloquea_tras_5_contrasenas_incorrectas(client):
    h = _sesion(client)
    for _ in range(5):
        assert _borrar(client, h, "Incorrecta1").status_code == 403
    r = _borrar(client, h, "Clave1234")                       # ni la correcta pasa durante el bloqueo
    assert r.status_code == 429 and r.json()["codigo"] == "DEMASIADOS_INTENTOS"
    assert client.get(f"{BASE}/me", headers=h).status_code == 200     # la sesión sigue viva: no es un 401


def test_borrar_cuenta_con_la_contrasena_correcta_sigue_funcionando(client):
    h = _sesion(client)
    for _ in range(4):
        _borrar(client, h, "Incorrecta1")
    assert _borrar(client, h, "Clave1234").status_code == 204
