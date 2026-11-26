"""/api/v1/cuentas/{id}/movimientos: lo que pasó en una cuenta, con o sin estado de cuenta."""
from datetime import date
from decimal import Decimal

import pytest

from app.models import EstadoCuenta, Movimiento
from tests.conftest import TARJETA, TestSession

CUENTAS = "/api/v1/cuentas"


def _cuenta(client, h, tipo="debito", **extra):
    r = client.post(CUENTAS, json={"tipo": tipo, "nombre": "Nómina", **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _url(cuenta_id, mov_id=None):
    return f"{CUENTAS}/{cuenta_id}/movimientos" + (f"/{mov_id}" if mov_id else "")


def _mov(**cambios):
    return {"fecha": "2026-03-10", "descripcion": "Nómina quincena", "monto": 5000, "tipo": "abono", **cambios}


def _crear(client, h, cuenta_id, **cambios):
    r = client.post(_url(cuenta_id), json=_mov(**cambios), headers=h)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def debito(client, h):
    return _cuenta(client, h)


def _estado_con_linea(uid, tarjeta_id, **linea):
    """Un estado de cuenta con una línea extraída: no hay endpoint de alta (falta /estados-cuenta/confirmar)."""
    with TestSession() as db:
        e = EstadoCuenta(usuario_id=uid, tarjeta_id=tarjeta_id, periodo_inicio=date(2026, 2, 11),
                         fecha_corte=date(2026, 3, 10), fecha_limite_pago=date(2026, 3, 30),
                         saldo_al_corte=Decimal("1000"), estatus="revisado")
        db.add(e)
        db.flush()
        m = Movimiento(usuario_id=uid, cuenta_id=tarjeta_id, estado_cuenta_id=e.id, origen="extraido",
                       estado_revision="pendiente", fecha=date(2026, 3, 5), descripcion="OXXO",
                       monto=Decimal("85.50"), tipo="cargo", fecha_extraida=date(2026, 3, 5),
                       descripcion_extraida="OXXO", monto_extraido=Decimal("85.50"), tipo_extraido="cargo",
                       **linea)
        db.add(m)
        db.commit()
        return e.id, m.id


# ------------------------------------------------------------------ alta
def test_requiere_token(client, debito):
    assert client.get(_url(debito)).status_code == 401
    assert client.post(_url(debito), json=_mov()).status_code == 401


def test_movimiento_manual_en_debito_sin_estado_de_cuenta(client, h, debito):
    m = _crear(client, h, debito)
    assert m["cuenta_id"] == debito and m["estado_cuenta_id"] is None
    assert (m["origen"], m["estado_revision"], m["tipo"], m["monto"]) == ("manual", "confirmado", "abono", 5000.0)


def test_cargo_en_debito_con_categoria_base(client, h, debito, cat):
    m = _crear(client, h, debito, tipo="cargo", monto=250.75, categoria_id=cat)
    assert m["categoria_id"] == cat and m["monto"] == 250.75


def test_en_efectivo_tambien(client, h, cat):
    efectivo = _cuenta(client, h, tipo="efectivo")
    assert _crear(client, h, efectivo, tipo="cargo", descripcion="Tianguis",
                  categoria_id=cat)["cuenta_id"] == efectivo


@pytest.mark.parametrize("tipo", ["pago", "interes", "comision", "mensualidad_msi"])
def test_debito_no_admite_tipos_de_credito(client, h, debito, tipo):
    r = client.post(_url(debito), json=_mov(tipo=tipo), headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "TIPO_NO_APLICA"


def test_credito_usa_pago_y_no_abono(client, h, tarjeta):
    assert _crear(client, h, tarjeta["id"], tipo="pago", monto=1200)["tipo"] == "pago"
    assert _crear(client, h, tarjeta["id"], tipo="comision", monto=99)["tipo"] == "comision"
    r = client.post(_url(tarjeta["id"]), json=_mov(tipo="abono"), headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "TIPO_NO_APLICA"


@pytest.mark.parametrize("cambio,codigo,campo", [
    ({"monto": 0}, "MONTO_INVALIDO", "monto"),
    ({"monto": -5}, "MONTO_INVALIDO", "monto"),
    ({"tipo": "regalo"}, "DATOS_INVALIDOS", "tipo"),
    ({"descripcion": ""}, "DATOS_INVALIDOS", "descripcion"),
    ({"fecha": "ayer"}, "DATOS_INVALIDOS", "fecha"),
    ({"fecha": "2026-03-16"}, "FECHA_INVALIDA", "fecha"),          # "hoy" es 15-mar-2026
    ({"usuario_id": 2}, "DATOS_INVALIDOS", "usuario_id"),
    ({"estado_cuenta_id": 1}, "DATOS_INVALIDOS", "estado_cuenta_id"),   # solo lo pone la extracción
    ({"origen": "extraido"}, "DATOS_INVALIDOS", "origen"),
])
def test_datos_invalidos(client, h, debito, cambio, codigo, campo):
    r = client.post(_url(debito), json=_mov(**cambio), headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == codigo
    assert campo in [e["campo"] for e in r.json()["campos"]]


def test_cuenta_inactiva_no_recibe_movimientos(client, h):
    c = _cuenta(client, h, activa=False)
    r = client.post(_url(c), json=_mov(), headers=h)
    assert r.status_code == 400 and r.json()["codigo"] == "CUENTA_INACTIVA"


# ------------------------------------------------------------- MSI y categorías
def _msi(client, h, tarjeta_id):
    r = client.post("/api/v1/msi", headers=h, json={
        "tarjeta_id": tarjeta_id, "descripcion": "Laptop", "monto_original": 6000,
        "num_mensualidades": 6, "fecha_compra": "2026-01-10"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_mensualidad_ligada_al_plan_de_su_tarjeta(client, h, tarjeta):
    plan = _msi(client, h, tarjeta["id"])
    m = _crear(client, h, tarjeta["id"], tipo="mensualidad_msi", monto=1000, plan_msi_id=plan)
    assert m["plan_msi_id"] == plan


def test_el_plan_debe_ser_de_la_misma_tarjeta(client, h, tarjeta):
    otra = client.post("/api/v1/tarjetas", json={**TARJETA, "nombre": "Otra", "ultimos_4": "9999"}, headers=h).json()
    plan_ajeno = _msi(client, h, otra["id"])
    r = client.post(_url(tarjeta["id"]), json=_mov(tipo="mensualidad_msi", plan_msi_id=plan_ajeno), headers=h)
    assert r.status_code == 404 and r.json()["codigo"] == "MSI_NO_ENCONTRADO"


def test_el_plan_de_otro_usuario_no_existe(client, h, h2, tarjeta):
    plan = _msi(client, h, tarjeta["id"])
    tarjeta2 = client.post("/api/v1/tarjetas", json=TARJETA, headers=h2).json()
    r = client.post(_url(tarjeta2["id"]), json=_mov(tipo="mensualidad_msi", plan_msi_id=plan), headers=h2)
    assert r.status_code == 404 and r.json()["codigo"] == "MSI_NO_ENCONTRADO"


def test_solo_una_mensualidad_se_liga_a_un_plan(client, h, tarjeta):
    plan = _msi(client, h, tarjeta["id"])
    r = client.post(_url(tarjeta["id"]), json=_mov(tipo="cargo", plan_msi_id=plan), headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "MSI_SOLO_MENSUALIDAD"


def test_categoria_de_otro_usuario_no_existe(client, h, h2, debito):
    ajena = client.post("/api/v1/categorias", json={"nombre": "Secreta"}, headers=h2).json()["id"]
    r = client.post(_url(debito), json=_mov(tipo="cargo", categoria_id=ajena), headers=h)
    assert r.status_code == 404 and r.json()["codigo"] == "CATEGORIA_NO_ENCONTRADA"


# ------------------------------------------------------------------ listado
def test_lista_el_mes_actual_con_totales(client, h, debito, cat):
    _crear(client, h, debito, monto=5000)
    _crear(client, h, debito, tipo="cargo", monto=1200.50, fecha="2026-03-12", categoria_id=cat)
    _crear(client, h, debito, tipo="cargo", monto=40, fecha="2026-02-20", categoria_id=cat)   # otro mes
    d = client.get(_url(debito), headers=h).json()
    assert d["mes"] == "2026-03" and d["cuenta_id"] == debito
    assert d["totales"] == {"entradas": 5000.0, "salidas": 1200.5, "neto": 3799.5}
    assert [m["fecha"] for m in d["movimientos"]] == ["2026-03-12", "2026-03-10"]    # más reciente primero


def test_lista_otro_mes(client, h, debito, cat):
    _crear(client, h, debito, tipo="cargo", monto=40, fecha="2026-02-20", categoria_id=cat)
    d = client.get(_url(debito), params={"mes": "2026-02"}, headers=h).json()
    assert d["mes"] == "2026-02" and d["totales"]["salidas"] == 40.0 and len(d["movimientos"]) == 1


@pytest.mark.parametrize("mes", ["2026-13", "26-03", "marzo", "2026-3"])
def test_mes_mal_formado(client, h, debito, mes):
    assert client.get(_url(debito), params={"mes": mes}, headers=h).status_code == 422


def test_en_credito_el_pago_es_entrada_y_el_cargo_salida(client, h, tarjeta):
    _crear(client, h, tarjeta["id"], tipo="cargo", monto=900)
    _crear(client, h, tarjeta["id"], tipo="interes", monto=100)
    _crear(client, h, tarjeta["id"], tipo="pago", monto=300)
    assert client.get(_url(tarjeta["id"]), headers=h).json()["totales"] == {
        "entradas": 300.0, "salidas": 1000.0, "neto": -700.0}


def test_lo_descartado_no_suma(client, h, tarjeta, usuario1):
    estado_id, mov_id = _estado_con_linea(usuario1[0], tarjeta["id"])
    d = client.get(_url(tarjeta["id"]), headers=h).json()
    assert d["totales"]["salidas"] == 85.5
    with TestSession() as db:
        db.get(Movimiento, mov_id).estado_revision = "descartado"
        db.commit()
    d = client.get(_url(tarjeta["id"]), headers=h).json()
    assert d["totales"] == {"entradas": 0.0, "salidas": 0.0, "neto": 0.0} and len(d["movimientos"]) == 1


def test_filtra_por_estado_de_cuenta(client, h, tarjeta, usuario1):
    estado_id, _ = _estado_con_linea(usuario1[0], tarjeta["id"])
    _crear(client, h, tarjeta["id"], tipo="cargo", monto=10, fecha="2026-01-02")   # manual, sin estado
    d = client.get(_url(tarjeta["id"]), params={"estado_cuenta_id": estado_id}, headers=h).json()
    assert d["mes"] is None and [m["descripcion"] for m in d["movimientos"]] == ["OXXO"]
    assert d["movimientos"][0]["estado_cuenta_id"] == estado_id and d["movimientos"][0]["origen"] == "extraido"


# ------------------------------------------------------------ editar y eliminar
def test_editar_cambia_solo_lo_enviado(client, h, debito, cat):
    m = _crear(client, h, debito, tipo="cargo", monto=100, descripcion="Super", categoria_id=cat)
    r = client.put(_url(debito, m["id"]), json={"monto": 150.25}, headers=h)
    assert r.status_code == 200 and r.json()["monto"] == 150.25 and r.json()["descripcion"] == "Super"
    assert r.json()["estado_revision"] == "confirmado"        # lo manual no pasa a 'corregido'


@pytest.mark.parametrize("cuerpo,codigo", [
    ({}, "DATOS_INVALIDOS"),
    ({"monto": 0}, "MONTO_INVALIDO"),
    ({"monto": None}, "DATOS_INVALIDOS"),
    ({"tipo": "pago"}, "TIPO_NO_APLICA"),
    ({"fecha": "2026-04-01"}, "FECHA_INVALIDA"),
    ({"cuenta_id": 5}, "DATOS_INVALIDOS"),
])
def test_editar_invalido(client, h, debito, cuerpo, codigo):
    m = _crear(client, h, debito)
    r = client.put(_url(debito, m["id"]), json=cuerpo, headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == codigo


def test_cambiar_el_tipo_con_plan_ligado_se_rechaza(client, h, tarjeta):
    plan = _msi(client, h, tarjeta["id"])
    m = _crear(client, h, tarjeta["id"], tipo="mensualidad_msi", monto=1000, plan_msi_id=plan)
    r = client.put(_url(tarjeta["id"], m["id"]), json={"tipo": "cargo"}, headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "MSI_SOLO_MENSUALIDAD"
    ok = client.put(_url(tarjeta["id"], m["id"]), json={"tipo": "cargo", "plan_msi_id": None}, headers=h)
    assert ok.status_code == 200 and ok.json()["plan_msi_id"] is None


def test_editar_una_linea_extraida_la_marca_corregida(client, h, tarjeta, usuario1):
    _, mov_id = _estado_con_linea(usuario1[0], tarjeta["id"])
    r = client.put(_url(tarjeta["id"], mov_id), json={"monto": 90}, headers=h)
    assert r.status_code == 200 and r.json()["estado_revision"] == "corregido" and r.json()["monto"] == 90.0
    with TestSession() as db:       # lo que leyó el PDF queda intacto
        m = db.get(Movimiento, mov_id)
        assert m.monto_extraido == Decimal("85.50") and m.corregido_en is not None


def test_eliminar(client, h, debito):
    m = _crear(client, h, debito)
    r = client.delete(_url(debito, m["id"]), headers=h)
    assert r.status_code == 200 and r.json() == {"id": m["id"], "eliminado": True}
    assert client.delete(_url(debito, m["id"]), headers=h).status_code == 404
    assert client.get(_url(debito), headers=h).json()["movimientos"] == []


# ---------------------------------------------------------------- aislamiento
def test_no_se_toca_la_cuenta_de_otro_usuario(client, h, h2, debito):
    m = _crear(client, h, debito)
    casos = (("get", _url(debito), None), ("post", _url(debito), _mov()),
             ("put", _url(debito, m["id"]), {"monto": 1}), ("delete", _url(debito, m["id"]), None))
    for metodo, url, cuerpo in casos:
        r = getattr(client, metodo)(url, headers=h2, **({"json": cuerpo} if cuerpo else {}))
        assert r.status_code == 404 and r.json()["codigo"] == "CUENTA_NO_ENCONTRADA", metodo
    assert client.get(_url(debito), headers=h).json()["movimientos"][0]["monto"] == 5000.0   # intacto


def test_un_movimiento_no_se_alcanza_por_otra_cuenta(client, h, debito):
    otra = _cuenta(client, h, tipo="ahorro", nombre="Ahorro")
    m = _crear(client, h, debito)
    for metodo, cuerpo in (("put", {"monto": 1}), ("delete", None)):
        r = getattr(client, metodo)(_url(otra, m["id"]), headers=h, **({"json": cuerpo} if cuerpo else {}))
        assert r.status_code == 404 and r.json()["codigo"] == "MOVIMIENTO_NO_ENCONTRADO", metodo


def test_borrar_la_tarjeta_borra_sus_movimientos(client, h, tarjeta):
    _crear(client, h, tarjeta["id"], tipo="cargo", monto=50)
    assert client.delete(f"/api/v1/tarjetas/{tarjeta['id']}", headers=h).status_code == 200
    assert client.get(_url(tarjeta["id"]), headers=h).status_code == 404
    with TestSession() as db:
        assert db.query(Movimiento).count() == 0
