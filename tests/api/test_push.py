"""Push de la PWA (T50, RF-69): alta y baja de suscripciones, SSRF, y envío con un proveedor simulado (sin red)."""
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import Alerta, PushSuscripcion
from app.services import notificaciones
from app.services.notificaciones import ErrorPush, SuscripcionVencida
from app.services.notificaciones.webpush import WebPushCliente
from tests.conftest import TARJETA, TestSession
from tests.utilidades_correo import CorreoFalso

URL = "/api/v1/notificaciones/suscripcion"
CONFIG = "/api/v1/alertas/configuracion"
LLAVES = {"p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u", "auth": "tBHItJI5svbpez7KI4CCXg"}
FCM = "https://fcm.googleapis.com/fcm/send/abc123def456ghi789"
ALTA = {**TARJETA, "saldo_actual": 15234.56, "limite_credito": 20123}


class PushFalso:
    def __init__(self):
        self.enviados: list[tuple[str, dict]] = []
        self.errores: dict[str, Exception] = {}

    def enviar(self, endpoint, p256dh, auth, carga):
        if endpoint in self.errores:
            raise self.errores[endpoint]
        self.enviados.append((endpoint, carga))


@pytest.fixture
def push(monkeypatch):
    falso = PushFalso()
    monkeypatch.setattr(notificaciones, "cliente_push", lambda: falso)
    return falso


@pytest.fixture
def correo(monkeypatch):
    falso = CorreoFalso()
    monkeypatch.setattr(notificaciones, "cliente_correo", lambda: falso)
    return falso


def _subs():
    with TestSession() as db:
        return list(db.scalars(select(PushSuscripcion).order_by(PushSuscripcion.id)))


def _alta(client, h, endpoint=FCM):
    return client.post(URL, json={"endpoint": endpoint, "keys": LLAVES}, headers=h)


def _canales(client, h, correo, push_):
    r = client.put(CONFIG, json={"canales": {"correo": correo, "push": push_}}, headers=h)
    assert r.status_code == 200, r.text


# ------------------------------------------------------------ suscripción
def test_requiere_token(client):
    assert client.post(URL, json={"endpoint": FCM, "keys": LLAVES}).status_code == 401
    assert client.request("DELETE", URL, json={"endpoint": FCM}).status_code == 401


def test_registra_y_repetir_no_duplica(client, h):
    assert _alta(client, h).status_code == 204
    assert _alta(client, h).status_code == 204
    assert len(_subs()) == 1


def test_acepta_el_formato_de_tojson_con_expiration_time(client, h):
    r = client.post(URL, json={"endpoint": FCM, "expirationTime": None, "keys": LLAVES}, headers=h)
    assert r.status_code == 204


@pytest.mark.parametrize("endpoint", [
    "http://fcm.googleapis.com/fcm/send/abc123def456ghi789",           # sin https
    "https://localhost/fcm/send/abc123def456ghi789",                   # servicio interno
    "https://169.254.169.254/latest/meta-data/aaaaaaaaaaa",            # metadatos de la nube
    "https://fcm.googleapis.com.evil.example/fcm/send/abc123def456",   # dominio que solo lo contiene
    "https://evil.example/https://fcm.googleapis.com/abc123def456",    # el host permitido va en la ruta
    "https://user:pass@fcm.googleapis.com/fcm/send/abc123def456ghi",  # credenciales en la URL
    "https://fcm.googleapis.com:8443/fcm/send/abc123def456ghi789",     # otro puerto
    "https://notmozilla.com/push/abc123def456ghi789",
])
def test_rechaza_direcciones_que_no_son_de_un_servicio_de_push(client, h, endpoint):
    r = _alta(client, h, endpoint)
    assert r.status_code == 422 and r.json()["codigo"] == "DATOS_INVALIDOS"
    assert _subs() == []


@pytest.mark.parametrize("endpoint", [
    "https://updates.push.services.mozilla.com/wpush/v2/abc123def456",
    "https://web.push.apple.com/QGxkjfhasdkjfh123",
    "https://wns2-par02p.notify.windows.com/w/?token=abc123def456",
])
def test_acepta_los_servicios_de_push_de_los_navegadores(client, h, endpoint):
    assert _alta(client, h, endpoint).status_code == 204


@pytest.mark.parametrize("cuerpo", [
    {"endpoint": FCM}, {"keys": LLAVES}, {"endpoint": FCM, "keys": {"p256dh": LLAVES["p256dh"]}},
    {"endpoint": FCM, "keys": {**LLAVES, "auth": "no es base64!"}},
    {"endpoint": FCM, "keys": LLAVES, "usuario_id": 2},
])
def test_cuerpo_invalido(client, h, cuerpo):
    assert client.post(URL, json=cuerpo, headers=h).status_code == 422


def test_la_baja_es_idempotente_y_solo_toca_lo_propio(client, h, h2):
    _alta(client, h)
    assert client.request("DELETE", URL, json={"endpoint": FCM}, headers=h2).status_code == 204
    assert len(_subs()) == 1                                    # otro usuario no la puede borrar
    assert client.request("DELETE", URL, json={"endpoint": FCM}, headers=h).status_code == 204
    assert client.request("DELETE", URL, json={"endpoint": FCM}, headers=h).status_code == 204
    assert _subs() == []


def test_se_conservan_solo_las_diez_mas_recientes(client, h):
    for i in range(12):
        assert _alta(client, h, f"https://fcm.googleapis.com/fcm/send/dispositivo-numero-{i:02d}").status_code == 204
    assert [s.endpoint[-2:] for s in _subs()] == [f"{i:02d}" for i in range(2, 12)]


# ------------------------------------------------------------ envío
def _provocar_alerta(client, h):
    assert client.post("/api/v1/tarjetas", json=ALTA, headers=h).status_code == 201


def test_con_push_activo_manda_un_aviso_sin_datos_y_marca_la_alerta(client, h, push, correo):
    _alta(client, h)
    _canales(client, h, correo=False, push_=True)
    _provocar_alerta(client, h)
    assert len(push.enviados) == 1 and correo.enviados == []
    endpoint, carga = push.enviados[0]
    assert endpoint == FCM and carga == {"titulo": "IkaMoney", "cuerpo": "Tienes un aviso nuevo en IkaMoney.",
                                         "url": "/alertas"}
    with TestSession() as db:
        assert all(a.notificada_en is not None for a in db.scalars(select(Alerta)))
    assert "15234" not in str(carga) and "BBVA" not in str(carga)


def test_con_el_canal_apagado_no_manda_push(client, h, push, correo):
    _alta(client, h)                                            # suscrito, pero canal_push es falso por defecto
    _provocar_alerta(client, h)
    assert push.enviados == [] and len(correo.enviados) == 1


def test_sin_suscripciones_no_manda_nada_ni_marca_la_alerta(client, h, push, correo):
    _canales(client, h, correo=False, push_=True)
    _provocar_alerta(client, h)
    assert push.enviados == []
    with TestSession() as db:
        assert all(a.notificada_en is None for a in db.scalars(select(Alerta)))


def test_una_suscripcion_vencida_se_borra_y_las_demas_siguen(client, h, push):
    otra = "https://updates.push.services.mozilla.com/wpush/v2/abc123def456"
    _alta(client, h)
    _alta(client, h, otra)
    _canales(client, h, correo=False, push_=True)
    push.errores[FCM] = SuscripcionVencida("el servicio de push respondió 410")
    _provocar_alerta(client, h)
    assert [e for e, _ in push.enviados] == [otra]
    assert [s.endpoint for s in _subs()] == [otra]


def test_si_falla_el_push_la_escritura_termina_y_se_reintenta_despues(client, h, push):
    _alta(client, h)
    _canales(client, h, correo=False, push_=True)
    push.errores[FCM] = ErrorPush("el servicio de push respondió 503")
    _provocar_alerta(client, h)                                 # la escritura no se rompe
    with TestSession() as db:
        assert all(a.notificada_en is None for a in db.scalars(select(Alerta)))   # queda para la revisión diaria
    del push.errores[FCM]
    monkey_llave = {"X-Llave-Interna": "llave-de-prueba"}
    settings.cron_secret = "llave-de-prueba"
    try:
        r = client.post("/api/internos/revision-diaria", headers=monkey_llave)
    finally:
        settings.cron_secret = ""
    assert r.status_code == 200 and r.json()["avisos_enviados"] == 1 and len(push.enviados) == 1


def test_si_sale_por_correo_aunque_falle_el_push_la_alerta_se_marca(client, h, push, correo):
    _alta(client, h)
    _canales(client, h, correo=True, push_=True)
    push.errores[FCM] = ErrorPush("x")
    _provocar_alerta(client, h)
    assert len(correo.enviados) == 1
    with TestSession() as db:
        assert all(a.notificada_en is not None for a in db.scalars(select(Alerta)))


def test_sin_llaves_vapid_no_hay_cliente_de_push(monkeypatch):
    notificaciones.cliente_push.cache_clear()
    monkeypatch.setattr(settings, "vapid_privada", "")
    monkeypatch.setattr(settings, "vapid_contacto", "mailto:avisos@ejemplo.com")
    assert notificaciones.cliente_push() is None
    notificaciones.cliente_push.cache_clear()


# ------------------------------------------------------------ cliente Web Push (la librería, sustituida)
class _RespuestaFalsa:
    def __init__(self, codigo):
        self.status_code = codigo


class _ErrorHttp(Exception):
    def __init__(self, codigo):
        super().__init__("mensaje con https://fcm.googleapis.com/secreto")
        self.response = _RespuestaFalsa(codigo)


def _cliente(fn):
    return WebPushCliente("privada", "mailto:avisos@ejemplo.com", 5, enviar_fn=fn)


def test_el_cliente_manda_el_formato_de_pywebpush():
    visto = {}
    _cliente(lambda **kw: visto.update(kw)).enviar(FCM, "P", "A", {"titulo": "IkaMoney", "cuerpo": "Ñandú"})
    assert visto["subscription_info"] == {"endpoint": FCM, "keys": {"p256dh": "P", "auth": "A"}}
    assert visto["vapid_claims"] == {"sub": "mailto:avisos@ejemplo.com"} and visto["ttl"] == 86400
    assert "Ñandú" in visto["data"]


@pytest.mark.parametrize("codigo", [404, 410])
def test_el_cliente_distingue_la_suscripcion_vencida(codigo):
    def falla(**kw):
        raise _ErrorHttp(codigo)
    with pytest.raises(SuscripcionVencida):
        _cliente(falla).enviar(FCM, "P", "A", {})


def test_el_cliente_no_filtra_la_direccion_en_el_error():
    def falla(**kw):
        raise _ErrorHttp(500)
    with pytest.raises(ErrorPush) as e:
        _cliente(falla).enviar(FCM, "P", "A", {})
    assert "fcm.googleapis.com" not in str(e.value) and "500" in str(e.value)
