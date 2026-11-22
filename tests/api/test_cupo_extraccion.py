"""Cupo de lecturas con IA por usuario (H-04): 5 gratis en total, solo cuentan las exitosas.

Con un cliente de IA falso: nunca se llama a Gemini. La concurrencia real (SELECT ... FOR UPDATE) no se
puede probar en SQLite, que ignora el bloqueo."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import limites
from app.core.seguridad import crear_token
from app.main import app
from app.models import ExtraccionIa, Usuario
from app.services.estados_cuenta import cupo as servicio_cupo
from app.services.estados_cuenta import privacidad
from app.services.ia import IaNoDisponible, obtener_cliente_ia
from tests.conftest import TestSession
from tests.utilidades_ia import LINEAS_ESTADO, SIN_TIEMPO, ClienteFalso, pdf_minimo, respuesta

EXTRAER = "/api/v1/estados-cuenta/extraer"
CUPO = "/api/v1/estados-cuenta/cupo"


@pytest.fixture
def ia():
    falso = ClienteFalso()
    app.dependency_overrides[obtener_cliente_ia] = lambda: falso
    yield falso
    app.dependency_overrides.pop(obtener_cliente_ia, None)


@pytest.fixture
def reloj(monkeypatch):
    """Reloj del freno: la prueba lo adelanta para no toparse con el límite de 3 intentos cada 10 minutos."""
    t = [1000.0]
    monkeypatch.setattr(limites, "_reloj", lambda: t[0])
    return t


def _usuario(nombre, correo):
    with TestSession() as db:
        u = Usuario(nombre=nombre, correo=correo, contrasena_hash="x")
        db.add(u)
        db.commit()
        return {"Authorization": f"Bearer {crear_token(u.id)}"}


@pytest.fixture
def ha():
    return _usuario("Ana Lucía Pérez Muñoz", "ana@ejemplo.com")


@pytest.fixture
def hb():
    return _usuario("Beto Ramírez Soto", "beto@ejemplo.com")


def _subir(client, headers, contenido=None, reloj=None):
    if reloj is not None:
        reloj[0] += 11 * 60   # sale de la ventana del freno
    contenido = pdf_minimo(LINEAS_ESTADO) if contenido is None else contenido
    return client.post(EXTRAER, files={"archivo": ("estado.pdf", contenido, "application/pdf")},
                       headers=headers)


def _cupo(client, headers):
    r = client.get(CUPO, headers=headers)
    assert r.status_code == 200
    return r.json()


def _filas(estado=None):
    with TestSession() as db:
        q = select(func.count()).select_from(ExtraccionIa)
        if estado:
            q = q.where(ExtraccionIa.estado == estado)
        return db.scalar(q)


def test_el_cupo_requiere_token(client):
    assert client.get(CUPO).status_code == 401


def test_cupo_inicial(client, ha):
    assert _cupo(client, ha) == {"limite": 5, "usados": 0, "restantes": 5}


def test_cinco_lecturas_pasan_y_la_sexta_responde_403_sin_llamar_a_la_ia(client, ha, ia, reloj):
    for n in range(1, 6):
        assert _subir(client, ha, reloj=reloj).status_code == 200
        assert _cupo(client, ha) == {"limite": 5, "usados": n, "restantes": 5 - n}
    r = _subir(client, ha, reloj=reloj)
    assert (r.status_code, r.json()["codigo"]) == (403, "CUPO_AGOTADO")
    assert "a mano" in r.json()["mensaje"]
    assert len(ia.prompts) == 5          # la sexta no llegó a la IA
    assert _filas("exitosa") == 5


def test_el_limite_se_configura(client, ha, ia, reloj, monkeypatch):
    monkeypatch.setattr(servicio_cupo.settings, "ia_extracciones_gratis", 1)
    assert _subir(client, ha, reloj=reloj).status_code == 200
    assert _subir(client, ha, reloj=reloj).json()["codigo"] == "CUPO_AGOTADO"


def test_cupo_agotado_no_procesa_el_pdf(client, ha, ia, reloj):
    for _ in range(5):
        _subir(client, ha, reloj=reloj)
    # Ni siquiera un archivo inválido llega a leerse: la respuesta es el 403
    r = _subir(client, ha, b"no soy un pdf", reloj=reloj)
    assert (r.status_code, r.json()["codigo"]) == (403, "CUPO_AGOTADO")


@pytest.mark.parametrize("caso", ["no_es_estado", "ilegible", "sensibles", "ia_caida", "ia_timeout", "json_malo"])
def test_lo_que_falla_no_gasta_lectura(client, ha, ia, reloj, monkeypatch, caso):
    contenido = None
    if caso == "no_es_estado":
        contenido = pdf_minimo(["Receta de enchiladas", "Tortillas, salsa verde y queso"])
    elif caso == "ilegible":
        contenido = b"%PDF-1.4\nesto no es un PDF de verdad"
    elif caso == "sensibles":
        monkeypatch.setattr(privacidad, "limpiar_texto", lambda texto, terminos=(): texto)
    elif caso == "ia_caida":
        ia._respuestas = [IaNoDisponible("Gemini respondió 503")]
    elif caso == "ia_timeout":
        ia._respuestas = [SIN_TIEMPO]
    elif caso == "json_malo":
        ia._respuestas = ["esto no es JSON"]
    assert _subir(client, ha, contenido, reloj).status_code in (400, 503)
    assert _cupo(client, ha)["usados"] == 0
    assert _filas() == 0                 # y no queda ninguna reserva colgada


def test_un_error_inesperado_tampoco_gasta_lectura(ha, ia, reloj):
    ia._respuestas = [RuntimeError("falla interna")]
    cliente = TestClient(app, raise_server_exceptions=False)
    assert _subir(cliente, ha, reloj=reloj).status_code == 500
    assert _filas() == 0
    assert _cupo(cliente, ha)["usados"] == 0


def test_una_lectura_fallida_deja_el_lugar_para_la_siguiente(client, ha, ia, reloj):
    ia._respuestas = [IaNoDisponible("caída"), respuesta()]
    assert _subir(client, ha, reloj=reloj).status_code == 503
    assert _subir(client, ha, reloj=reloj).status_code == 200
    assert _cupo(client, ha)["usados"] == 1


def test_los_usuarios_no_se_mezclan(client, ha, hb, ia, reloj):
    for _ in range(5):
        _subir(client, ha, reloj=reloj)
    assert _cupo(client, ha)["restantes"] == 0
    assert _cupo(client, hb) == {"limite": 5, "usados": 0, "restantes": 5}
    assert _subir(client, hb, reloj=reloj).status_code == 200


def test_freno_de_tres_intentos_cada_diez_minutos(client, ha, ia, reloj):
    for _ in range(3):
        assert _subir(client, ha).status_code == 200
    r = _subir(client, ha)
    assert (r.status_code, r.json()["codigo"]) == (429, "DEMASIADOS_INTENTOS")
    assert int(r.headers["Retry-After"]) > 0
    assert len(ia.prompts) == 3
    assert _cupo(client, ha)["usados"] == 3   # el 429 no gasta lectura
    reloj[0] += 11 * 60
    assert _subir(client, ha).status_code == 200


def test_el_freno_es_por_usuario(client, ha, hb, ia, reloj):
    for _ in range(3):
        _subir(client, ha)
    assert _subir(client, ha).status_code == 429
    assert _subir(client, hb).status_code == 200


def test_una_reserva_vieja_no_cuenta_y_una_reciente_si(client, ha, ia):
    with TestSession() as db:
        uid = db.scalar(select(Usuario.id).where(Usuario.correo == "ana@ejemplo.com"))
        ahora = servicio_cupo._ahora()
        db.add_all([ExtraccionIa(usuario_id=uid, estado="en_curso", reservada_en=ahora - timedelta(minutes=3)),
                    ExtraccionIa(usuario_id=uid, estado="en_curso", reservada_en=ahora - timedelta(seconds=20))])
        db.commit()
    assert _cupo(client, ha) == {"limite": 5, "usados": 1, "restantes": 4}


def test_la_tabla_no_guarda_nada_del_pdf(client, ha, ia):
    assert _subir(client, ha).status_code == 200
    columnas = {c.name for c in ExtraccionIa.__table__.columns}
    assert columnas == {"id", "usuario_id", "estado", "reservada_en", "creado_en", "actualizado_en"}


def test_borrar_la_cuenta_borra_el_contador(client, ha, ia):
    # Límite conocido (documentado en docs/ESTADOS_CUENTA.md): el contador vive con el usuario
    assert _subir(client, ha).status_code == 200
    with TestSession() as db:
        db.delete(db.scalar(select(Usuario).where(Usuario.correo == "ana@ejemplo.com")))
        db.commit()
    assert _filas() == 0
