"""POST /api/v1/estados-cuenta/confirmar (T32, N1): todo o nada, sin duplicar y con aislamiento por usuario."""
import copy
import uuid
from datetime import date

import pytest
from sqlalchemy import func, select, text

from app.models import EstadoCuenta, Movimiento, PlanMsi, Tarjeta
from tests.conftest import TARJETA, TestSession

URL = "/api/v1/estados-cuenta/confirmar"


def _cuerpo(**cambios):
    cuerpo = {
        "claveConfirmacion": str(uuid.uuid4()),
        "destino": {"tipo": "nueva", "nombre": "Nómina BBVA"},
        "fechaCorte": "2026-03-10",
        "tarjeta": {"banco": "BBVA", "limiteCredito": 20000, "saldoActual": 3750, "tasaAnual": 48,
                    "pagoMinimo": 300, "pagoNoIntereses": 1250, "diaCorte": 10, "diaLimitePago": 30},
        "movimientos": [
            {"fecha": "2026-03-02", "concepto": "SUPERMERCADO", "monto": 1000, "origen": "extraido",
             "editadoPorUsuario": False, "original": None},
            {"fecha": "2026-03-05", "concepto": "GASOLINA", "monto": 500, "origen": "extraido",
             "editadoPorUsuario": True,
             "original": {"fecha": "2026-03-05", "concepto": "GASOLINERA", "monto": 450}},
            {"fecha": "2026-03-06", "concepto": "Café", "monto": 80, "origen": "manual",
             "editadoPorUsuario": False, "original": None},
        ],
        "msi": [{"descripcion": "TIENDA EJEMPLO", "montoTotal": 3000, "meses": 12, "mensualidadesPagadas": 2,
                 "fechaCompra": None, "origen": "extraido", "editadoPorUsuario": False}],
    }
    cuerpo.update(cambios)
    return cuerpo


def _contar(modelo):
    with TestSession() as db:
        return db.scalar(select(func.count()).select_from(modelo))


def _todo():
    return {m.__name__: _contar(m) for m in (Tarjeta, EstadoCuenta, PlanMsi, Movimiento)}


def test_requiere_token(client):
    assert client.post(URL, json=_cuerpo()).status_code == 401


def test_con_tarjeta_nueva_guarda_todo(client, h):
    r = client.post(URL, json=_cuerpo(), headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["tarjetaNueva"] is True and d["planesCreados"] == 1 and d["movimientosGuardados"] == 3
    assert _todo() == {"Tarjeta": 1, "EstadoCuenta": 1, "PlanMsi": 1, "Movimiento": 3}

    t = client.get(f"/api/v1/tarjetas/{d['tarjetaId']}", headers=h).json()
    assert (t["nombre"], t["banco"], t["limite_credito"], t["saldo_actual"], t["dia_pago"]) == \
           ("Nómina BBVA", "BBVA", 20000, 3750, 30)
    planes = client.get(f"/api/v1/msi?tarjeta_id={d['tarjetaId']}", headers=h).json()
    assert len(planes) == 1 and planes[0]["origen"] == "extraido" and planes[0]["monto_mensualidad"] == 250
    assert planes[0]["fecha_compra"] == "2026-01-10"      # corte − 2 mensualidades pagadas

    with TestSession() as db:
        e = db.scalar(select(EstadoCuenta))
        assert (e.periodo_inicio, e.fecha_corte, e.fecha_limite_pago) == \
               (date(2026, 2, 11), date(2026, 3, 10), date(2026, 3, 30))
        assert e.estatus == "revisado" and e.archivo_ref is None
        assert float(e.saldo_al_corte) == 3750 and float(e.pago_minimo) == 300


def test_con_tarjeta_existente_la_actualiza(client, h, tarjeta):
    cuerpo = _cuerpo(destino={"tipo": "existente", "tarjetaId": tarjeta["id"]})
    r = client.post(URL, json=cuerpo, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["tarjetaNueva"] is False and r.json()["tarjetaId"] == tarjeta["id"]
    t = client.get(f"/api/v1/tarjetas/{tarjeta['id']}", headers=h).json()
    assert t["saldo_actual"] == 3750 and t["nombre"] == TARJETA["nombre"] and t["ultimos_4"] == "1234"
    assert _todo()["Tarjeta"] == 1


def test_los_movimientos_se_ven_en_la_cuenta(client, h):
    d = client.post(URL, json=_cuerpo(), headers=h).json()
    r = client.get(f"/api/v1/cuentas/{d['tarjetaId']}/movimientos?mes=2026-03", headers=h)
    assert r.status_code == 200
    movs = {m["descripcion"]: m for m in r.json()["movimientos"]}
    assert set(movs) == {"SUPERMERCADO", "GASOLINA", "Café"}
    assert movs["SUPERMERCADO"]["estado_revision"] == "confirmado"
    assert movs["GASOLINA"]["estado_revision"] == "corregido"
    assert movs["Café"]["origen"] == "manual" and movs["Café"]["estado_cuenta_id"] == d["estadoCuentaId"]


def test_guarda_lo_extraido_y_lo_corregido(client, h):
    client.post(URL, json=_cuerpo(), headers=h)
    with TestSession() as db:
        m = {x.descripcion: x for x in db.scalars(select(Movimiento))}
    g = m["GASOLINA"]
    assert (g.descripcion_extraida, float(g.monto_extraido), g.corregido_en is not None) == ("GASOLINERA", 450, True)
    s = m["SUPERMERCADO"]                     # sin corregir: lo extraído es igual a lo guardado
    assert (s.descripcion_extraida, float(s.monto_extraido), s.corregido_en) == ("SUPERMERCADO", 1000, None)
    c = m["Café"]                             # a mano: nada extraído (lo exige el check de schema.sql)
    assert (c.descripcion_extraida, c.monto_extraido, c.fecha_extraida, c.tipo_extraido) == (None,) * 4


def test_los_montos_se_guardan_cifrados(client, h):
    client.post(URL, json=_cuerpo(), headers=h)
    with TestSession() as db:
        crudos = [r[0] for r in db.execute(text("SELECT monto FROM movimiento"))]
        saldo = db.execute(text("SELECT saldo_al_corte FROM estado_cuenta")).scalar()
    assert all(str(v).startswith("v1:") for v in crudos) and str(saldo).startswith("v1:")


def test_todo_o_nada_un_msi_invalido_no_deja_nada(client, h):
    malo = {"descripcion": "Compra enorme", "montoTotal": 900000, "meses": 12, "mensualidadesPagadas": 0,
            "fechaCompra": None, "origen": "extraido", "editadoPorUsuario": False}
    bueno = _cuerpo()["msi"][0]
    r = client.post(URL, json=_cuerpo(msi=[bueno, bueno, malo]), headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "CREDITO_INSUFICIENTE"
    assert r.json()["campos"][0]["campo"].startswith("msi.2.")
    assert _todo() == {"Tarjeta": 0, "EstadoCuenta": 0, "PlanMsi": 0, "Movimiento": 0}


def test_todo_o_nada_un_movimiento_con_fecha_futura(client, h):
    cuerpo = _cuerpo()
    cuerpo["movimientos"][1]["fecha"] = "2026-12-01"
    r = client.post(URL, json=cuerpo, headers=h)
    assert r.status_code == 422 and r.json()["campos"][0]["campo"] == "movimientos.1.fecha"
    assert _todo() == {"Tarjeta": 0, "EstadoCuenta": 0, "PlanMsi": 0, "Movimiento": 0}


def test_todo_o_nada_no_modifica_una_tarjeta_existente(client, h, tarjeta):
    cuerpo = _cuerpo(destino={"tipo": "existente", "tarjetaId": tarjeta["id"]})
    cuerpo["msi"][0]["montoTotal"] = 900000
    assert client.post(URL, json=cuerpo, headers=h).status_code == 422
    assert client.get(f"/api/v1/tarjetas/{tarjeta['id']}", headers=h).json()["saldo_actual"] == 5000


def test_la_misma_clave_no_duplica(client, h):
    cuerpo = _cuerpo()
    primero = client.post(URL, json=cuerpo, headers=h)
    otra_vez = client.post(URL, json=copy.deepcopy(cuerpo), headers=h)
    assert (primero.status_code, otra_vez.status_code) == (201, 200)
    assert otra_vez.json() == primero.json()
    assert _todo() == {"Tarjeta": 1, "EstadoCuenta": 1, "PlanMsi": 1, "Movimiento": 3}


def test_mismo_corte_con_otra_clave_es_409(client, h, tarjeta):
    destino = {"tipo": "existente", "tarjetaId": tarjeta["id"]}
    assert client.post(URL, json=_cuerpo(destino=destino), headers=h).status_code == 201
    r = client.post(URL, json=_cuerpo(destino=destino, msi=[], movimientos=[]), headers=h)
    assert (r.status_code, r.json()["codigo"]) == (409, "ESTADO_DUPLICADO")
    assert _todo()["EstadoCuenta"] == 1


def test_tarjeta_de_otro_usuario_es_404(client, h, h2, tarjeta):
    r = client.post(URL, json=_cuerpo(destino={"tipo": "existente", "tarjetaId": tarjeta["id"]}), headers=h2)
    assert (r.status_code, r.json()["codigo"]) == (404, "TARJETA_NO_ENCONTRADA")
    assert _todo()["EstadoCuenta"] == 0


def test_la_misma_clave_de_otro_usuario_no_choca(client, h, h2):
    cuerpo = _cuerpo()
    assert client.post(URL, json=cuerpo, headers=h).status_code == 201
    assert client.post(URL, json=cuerpo, headers=h2).status_code == 201
    assert _contar(EstadoCuenta) == 2


def test_tarjeta_nueva_sin_los_datos_obligatorios_es_422(client, h):
    cuerpo = _cuerpo()
    cuerpo["tarjeta"] = {"banco": "BBVA"}
    r = client.post(URL, json=cuerpo, headers=h)
    assert r.status_code == 422
    assert {c["campo"] for c in r.json()["campos"]} >= {"tarjeta.limite_credito", "tarjeta.dia_corte"}
    assert _todo()["Tarjeta"] == 0


@pytest.mark.parametrize("cambio", [
    {"fechaCorte": "2026-12-01"},                                           # corte futuro
    {"claveConfirmacion": "no-es-uuid"},
    {"destino": {"tipo": "existente"}},                                     # falta tarjetaId
    {"destino": {"tipo": "nueva"}},                                         # falta nombre
    {"movimientos": [{"fecha": "2026-03-02", "concepto": "X", "monto": 0, "origen": "manual"}]},
    {"movimientos": [{"fecha": "2026-03-02", "concepto": "X", "monto": 5, "origen": "manual",
                      "original": {"fecha": "2026-03-02", "concepto": "X", "monto": 5}}]},
    {"msi": [{"descripcion": "X", "montoTotal": 100, "meses": 1}]},          # menos de 2 meses
    {"msi": [{"descripcion": "X", "montoTotal": -5, "meses": 6}]},
    {"campoExtra": 1},
    {"movimientos": [{"fecha": "2026-03-02", "concepto": "X", "monto": 1, "origen": "manual"}] * 501},
])
def test_datos_invalidos(client, h, cambio):
    r = client.post(URL, json=_cuerpo(**cambio), headers=h)
    assert r.status_code == 422, r.text
    assert _todo() == {"Tarjeta": 0, "EstadoCuenta": 0, "PlanMsi": 0, "Movimiento": 0}


def test_los_movimientos_no_cambian_el_saldo(client, h, tarjeta):
    cuerpo = _cuerpo(destino={"tipo": "existente", "tarjetaId": tarjeta["id"]})
    cuerpo["tarjeta"]["saldoActual"] = None
    assert client.post(URL, json=cuerpo, headers=h).status_code == 201
    assert client.get(f"/api/v1/tarjetas/{tarjeta['id']}", headers=h).json()["saldo_actual"] == 5000


def test_lo_pagado_despues_del_corte_se_descuenta_del_saldo_del_pdf(client, h, tarjeta):
    cuenta = client.post("/api/v1/cuentas", headers=h, json={
        "tipo": "debito", "nombre": "Nómina", "saldo_disponible": 20000}).json()["id"]
    for monto, fecha in ((200, "2026-03-08"), (1000, "2026-03-12")):   # antes y después del corte (día 10)
        r = client.post(f"/api/v1/tarjetas/{tarjeta['id']}/pagos", headers=h,
                        json={"monto": monto, "fecha": fecha, "desde_cuenta_id": cuenta})
        assert r.status_code == 201, r.text

    cuerpo = _cuerpo(destino={"tipo": "existente", "tarjetaId": tarjeta["id"]})
    d = client.post(URL, json=cuerpo, headers=h).json()
    assert (d["saldoTarjeta"], d["pagosDespuesDelCorte"]) == (2750, 1000)
    t = client.get(f"/api/v1/tarjetas/{tarjeta['id']}", headers=h).json()
    assert t["saldo_actual"] == 2750
    with TestSession() as db:
        assert float(db.scalar(select(EstadoCuenta)).saldo_al_corte) == 3750

    repetido = client.post(URL, json=cuerpo, headers=h).json()          # reintento: nada cambia
    assert (repetido["saldoTarjeta"], repetido["pagosDespuesDelCorte"]) == (2750, 1000)
