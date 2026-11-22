"""Sesión por cookie HttpOnly, revocación de tokens y defensa contra CSRF (H-08, A4, A5)."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import settings
from app.core.seguridad import crear_token, nombre_cookie_sesion
from app.main import app
from app.models import SesionCorte, TokenRevocado, Usuario
from app.services import notificaciones
from tests.conftest import TestSession
from tests.utilidades_correo import CorreoFalso

BASE = "/api/auth"
REGISTRO = {"nombre": "Ana Pérez", "correo": "ana@ejemplo.com", "contrasena": "Clave1234", "acepta_terminos": True}
LOGIN = {"correo": "ana@ejemplo.com", "contrasena": "Clave1234"}
COOKIE = "ikamoney_sesion"


def _registrar(client):
    return client.post(f"{BASE}/registro", json=REGISTRO)


def _set_cookie(r) -> str:
    cabeceras = [c for c in r.headers.get_list("set-cookie") if c.startswith(nombre_cookie_sesion() + "=")]
    assert len(cabeceras) == 1, r.headers.get_list("set-cookie")
    return cabeceras[0]


def _filas(modelo) -> int:
    with TestSession() as db:
        return db.scalar(select(func.count()).select_from(modelo))


def _ahora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)   # UTC sin zona, como las columnas DATETIME


def _otro_navegador() -> TestClient:
    return TestClient(app)


@pytest.fixture
def correo(monkeypatch):
    falso = CorreoFalso()
    monkeypatch.setattr(notificaciones, "cliente_correo", lambda: falso)
    return falso


# ------------------------------------------------------------------------- atributos de la cookie
def test_login_fija_una_cookie_httponly_samesite_strict_de_sesion(client):
    _registrar(client)
    r = client.post(f"{BASE}/login", json=LOGIN)
    c = _set_cookie(r).lower()
    assert "httponly" in c and "samesite=strict" in c and "path=/" in c
    assert "max-age" not in c and "expires" not in c        # cookie de sesión del navegador
    assert "domain" not in c                                # sin Domain: solo este host
    assert "secure" not in c                                # desarrollo va por http
    assert "access_token" not in r.json()                   # el token no se entrega al JavaScript


def test_el_registro_tambien_fija_la_cookie(client):
    r = _registrar(client)
    assert r.status_code == 201 and COOKIE in client.cookies
    assert set(r.json()) == {"expira_en", "usuario"}


def test_en_produccion_la_cookie_lleva_secure_y_el_prefijo_host(client, monkeypatch):
    monkeypatch.setattr(settings, "entorno", "produccion")
    r = _registrar(client)
    c = _set_cookie(r)
    assert c.startswith("__Host-ikamoney_sesion=")
    assert "Secure" in c and "HttpOnly" in c and "SameSite=strict" in c and "Path=/" in c
    assert "Domain" not in c


def test_la_cookie_sirve_en_endpoints_de_negocio(client):
    _registrar(client)
    assert client.get("/api/v1/tarjetas").status_code == 200
    assert client.get(f"{BASE}/me").json()["correo"] == "ana@ejemplo.com"


def test_una_cookie_con_basura_da_401(client):
    client.cookies.set(COOKIE, "basura")
    r = client.get(f"{BASE}/me")
    assert r.status_code == 401 and r.json()["codigo"] == "TOKEN_INVALIDO"


def test_una_cookie_con_un_token_de_recuperacion_no_sirve(client, correo):
    _registrar(client)
    client.post(f"{BASE}/recuperar-contrasena", json={"correo": "ana@ejemplo.com"})
    token = correo.enviados[0][2].split("#token=")[1].split()[0]
    otro = _otro_navegador()
    otro.cookies.set(COOKIE, token)
    assert otro.get(f"{BASE}/me").status_code == 401


def test_el_bearer_explicito_pesa_mas_que_la_cookie(client, h):
    _registrar(client)                                      # cookie de Ana en el navegador
    r = client.get(f"{BASE}/me", headers=h)                 # Bearer del usuario "uno"
    assert r.json()["correo"] == "uno@ejemplo.com"


def test_token_en_respuesta_es_opcional_para_la_transicion(client, monkeypatch):
    monkeypatch.setattr(settings, "token_en_respuesta", True)
    r = _registrar(client)
    assert r.json()["access_token"] and r.json()["token_type"] == "bearer"
    assert _otro_navegador().get(f"{BASE}/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).status_code == 200


# ------------------------------------------------------------------------------ logout y revocación
def test_logout_revoca_el_token_y_borra_la_cookie(client):
    _registrar(client)
    token = client.cookies.get(COOKIE)
    r = client.post(f"{BASE}/logout")
    assert r.status_code == 204
    borrada = _set_cookie(r).lower()
    assert "max-age=0" in borrada and "httponly" in borrada and "samesite=strict" in borrada
    assert COOKIE not in client.cookies
    # aunque alguien hubiera copiado el token, ya no sirve
    r = _otro_navegador().get(f"{BASE}/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401 and r.json()["codigo"] == "TOKEN_INVALIDO"
    assert _filas(TokenRevocado) == 1


def test_logout_con_bearer_tambien_revoca(client):
    _registrar(client)
    token = client.cookies.get(COOKIE)
    _otro_navegador().post(f"{BASE}/logout", headers={"Authorization": f"Bearer {token}"})
    assert client.get(f"{BASE}/me").status_code == 401


def test_logout_solo_cierra_esa_sesion(client):
    _registrar(client)
    segundo = _otro_navegador()
    segundo.post(f"{BASE}/login", json=LOGIN)
    segundo.post(f"{BASE}/logout")
    assert client.get(f"{BASE}/me").status_code == 200       # la sesión del otro navegador sigue viva
    assert segundo.get(f"{BASE}/me").status_code == 401


@pytest.mark.parametrize("cabeceras", [None, {"Authorization": "Bearer basura"}])
def test_logout_siempre_responde_204(client, cabeceras):
    r = client.post(f"{BASE}/logout", headers=cabeceras)
    assert r.status_code == 204 and _filas(TokenRevocado) == 0


def test_logout_con_un_token_vencido_responde_204_y_no_guarda_nada(client, usuario1):
    uid, _ = usuario1
    vencido = crear_token(uid, horas=-1)
    assert client.post(f"{BASE}/logout", headers={"Authorization": f"Bearer {vencido}"}).status_code == 204
    assert _filas(TokenRevocado) == 0


def test_logout_dos_veces_con_el_mismo_token_no_falla(client):
    _registrar(client)
    token = client.cookies.get(COOKIE)
    for _ in range(2):
        r = _otro_navegador().post(f"{BASE}/logout", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 204
    assert _filas(TokenRevocado) == 1


def test_logout_limpia_los_revocados_que_ya_vencieron(client, usuario1):
    uid, h = usuario1
    with TestSession() as db:
        db.add(TokenRevocado(jti="a" * 32, usuario_id=uid, expira_en=_ahora() - timedelta(hours=1)))
        db.add(TokenRevocado(jti="b" * 32, usuario_id=uid, expira_en=_ahora() + timedelta(hours=1)))
        db.commit()
    client.post(f"{BASE}/logout", headers=h)
    with TestSession() as db:
        jtis = {t.jti for t in db.scalars(select(TokenRevocado))}
    assert "a" * 32 not in jtis and "b" * 32 in jtis and len(jtis) == 2   # el vencido se fue; el de este logout entró


def test_el_logout_de_un_token_no_afecta_a_otro_usuario(client, h, h2):
    # el jti sale del propio token firmado: cerrar sesión con un token solo cierra ese token
    client.post(f"{BASE}/logout", headers=h)
    assert client.get(f"{BASE}/me", headers=h2).status_code == 200


# ------------------------------------------------------------ restablecer contraseña cierra sesiones
def _restablecer(client, correo_falso, nueva="Nueva12345"):
    client.post(f"{BASE}/recuperar-contrasena", json={"correo": "ana@ejemplo.com"})
    token = correo_falso.enviados[-1][2].split("#token=")[1].split()[0]
    return client.post(f"{BASE}/restablecer-contrasena", json={"token": token, "contrasena": nueva})


def test_restablecer_cierra_las_sesiones_abiertas(client, correo):
    _registrar(client)
    token_viejo = client.cookies.get(COOKIE)
    assert _restablecer(_otro_navegador(), correo).status_code == 204
    r = client.get(f"{BASE}/me")
    assert r.status_code == 401 and r.json()["codigo"] == "TOKEN_INVALIDO"
    assert _otro_navegador().get("/api/v1/tarjetas", headers={"Authorization": f"Bearer {token_viejo}"}).status_code == 401


def test_despues_de_restablecer_el_nuevo_login_si_sirve(client, correo):
    _registrar(client)
    _restablecer(client, correo)
    r = client.post(f"{BASE}/login", json={"correo": "ana@ejemplo.com", "contrasena": "Nueva12345"})
    assert r.status_code == 200
    assert client.get(f"{BASE}/me").status_code == 200
    with TestSession() as db:
        assert db.scalar(select(SesionCorte.version)) == 1


def test_cada_restablecimiento_sube_la_version(client, correo):
    _registrar(client)
    _restablecer(client, correo, "Nueva12345")
    client.post(f"{BASE}/login", json={"correo": "ana@ejemplo.com", "contrasena": "Nueva12345"})
    token_v1 = client.cookies.get(COOKIE)
    _restablecer(client, correo, "Otra123456")
    with TestSession() as db:
        assert db.scalar(select(SesionCorte.version)) == 2
    assert _otro_navegador().get(f"{BASE}/me", headers={"Authorization": f"Bearer {token_v1}"}).status_code == 401


def test_un_token_emitido_sin_version_vale_solo_mientras_no_haya_restablecimiento(client, correo):
    _registrar(client)
    uid = client.get(f"{BASE}/me").json()["id"]
    assert client.get(f"{BASE}/me", headers={"Authorization": f"Bearer {crear_token(uid)}"}).status_code == 200
    _restablecer(client, correo)
    assert client.get(f"{BASE}/me", headers={"Authorization": f"Bearer {crear_token(uid)}"}).status_code == 401
    assert client.get(f"{BASE}/me", headers={"Authorization": f"Bearer {crear_token(uid, version=1)}"}).status_code == 200


def test_borrar_la_cuenta_borra_la_cookie_y_las_tablas_de_sesion(client, correo):
    _registrar(client)
    _restablecer(client, correo)
    client.post(f"{BASE}/login", json={"correo": "ana@ejemplo.com", "contrasena": "Nueva12345"})
    otro = _otro_navegador()
    otro.post(f"{BASE}/login", json={"correo": "ana@ejemplo.com", "contrasena": "Nueva12345"})
    otro.post(f"{BASE}/logout")
    assert _filas(TokenRevocado) == 1 and _filas(SesionCorte) == 1
    r = client.request("DELETE", "/api/v1/cuenta", json={"contrasena": "Nueva12345"})
    assert r.status_code == 204
    assert "max-age=0" in _set_cookie(r).lower()
    assert _filas(TokenRevocado) == 0 and _filas(SesionCorte) == 0


# ----------------------------------------------------------------------------------------- CSRF
ORIGEN_MALO = {"Origin": "https://malicioso.example"}


@pytest.mark.parametrize("metodo,ruta,cuerpo", [
    ("POST", f"{BASE}/login", LOGIN),
    ("POST", f"{BASE}/registro", REGISTRO),
    ("POST", f"{BASE}/logout", None),
    ("DELETE", "/api/v1/cuenta", {"contrasena": "Clave1234"}),
])
def test_una_escritura_desde_otro_origen_se_rechaza(client, metodo, ruta, cuerpo):
    r = client.request(metodo, ruta, json=cuerpo, headers=ORIGEN_MALO)
    assert r.status_code == 403 and r.json()["codigo"] == "ORIGEN_NO_PERMITIDO"
    assert _filas(Usuario) == 0


def test_el_logout_desde_otro_origen_no_revoca_nada(client):
    _registrar(client)
    client.post(f"{BASE}/logout", headers=ORIGEN_MALO)
    assert client.get(f"{BASE}/me").status_code == 200 and _filas(TokenRevocado) == 0


def test_origen_nulo_tambien_se_rechaza(client):
    assert client.post(f"{BASE}/login", json=LOGIN, headers={"Origin": "null"}).status_code == 403


@pytest.mark.parametrize("origen", ["http://localhost:5173", "https://ikamoney-dun.vercel.app",
                                    "https://ikamoney-dun.vercel.app/"])
def test_los_origenes_del_frontend_pasan(client, origen):
    _registrar(client)
    assert client.post(f"{BASE}/login", json=LOGIN, headers={"Origin": origen}).status_code == 200


def test_el_origen_de_frontend_url_pasa(client, monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://app.ejemplo.mx/")
    _registrar(client)
    assert client.post(f"{BASE}/login", json=LOGIN, headers={"Origin": "https://app.ejemplo.mx"}).status_code == 200


def test_sin_origen_pasa_como_el_cron_o_curl(client):
    _registrar(client)
    assert client.post(f"{BASE}/login", json=LOGIN).status_code == 200


def test_las_lecturas_no_dependen_del_origen(client):
    _registrar(client)
    assert client.get(f"{BASE}/me", headers=ORIGEN_MALO).status_code == 200


def test_cors_no_permite_credenciales_de_otros_origenes(client):
    r = client.options(f"{BASE}/login", headers={"Origin": "http://localhost:5173",
                                                  "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-credentials" not in r.headers
    r = client.options(f"{BASE}/login", headers={**ORIGEN_MALO, "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers


def test_los_tokens_viejos_sin_iat_ni_jti_no_sirven(client, usuario1):
    uid, _ = usuario1
    viejo = jwt.encode({"sub": str(uid), "exp": _ahora() + timedelta(hours=1)},
                       settings.jwt_secret, algorithm=settings.jwt_algorithm)
    assert client.get(f"{BASE}/me", headers={"Authorization": f"Bearer {viejo}"}).status_code == 401
