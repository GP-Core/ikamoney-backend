"""Comportamiento de pago real (T25-v2). "Hoy" es el 15 de marzo de 2026 (conftest); la tarjeta de
prueba corta el día 10 y paga el 30: su último ciclo cerrado va del 10 al 30 de marzo."""
from datetime import date
from decimal import Decimal

import pytest

from app.services.comportamiento_pago import clasificar
from tests.conftest import TARJETA

SCORE = "/api/v1/score"
D = Decimal


@pytest.mark.parametrize("a_tiempo,despues,vencido,esperado", [
    (1000, 0, False, ("pago_total", False)),
    (600, 0, False, ("mas_del_minimo", False)),
    (100, 0, False, ("solo_minimo", False)),
    (0, 0, True, (None, False)),            # sin pagos: no se inventa un atraso
    (50, 0, False, (None, False)),          # todavía hay tiempo
    (50, 0, True, ("solo_minimo", True)),
    (0, 1000, True, ("solo_minimo", True)),
])
def test_clasificar(a_tiempo, despues, vencido, esperado):
    assert clasificar(D(a_tiempo), D(despues), D(1000), D(100), vencido, False) == esperado


def test_con_el_interruptor_lo_tardio_es_atraso():
    assert clasificar(D(0), D(500), D(1000), D(100), True, True) == ("con_atraso", True)


def test_sin_deuda_es_pago_total():
    assert clasificar(D(0), D(0), D(0), D(0), True, False) == ("pago_total", False)


@pytest.fixture
def preparado(client, h):
    """Un ingreso, una cuenta con dinero y una tarjeta que debe $5,000."""
    client.post("/api/v1/movimientos", headers=h, json={
        "tipo": "ingreso", "concepto": "Sueldo", "monto": 30000, "frecuencia": "mensual", "fecha": "2026-01-01"})
    cuenta = client.post("/api/v1/cuentas", headers=h, json={
        "tipo": "debito", "nombre": "Nómina", "saldo_disponible": 50000}).json()["id"]
    return cuenta, _tarjeta(client, h)


def _tarjeta(client, h, nombre="BBVA Azul", saldo=5000):
    r = client.post("/api/v1/tarjetas", headers=h, json={**TARJETA, "nombre": nombre, "saldo_actual": saldo})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _pagar(client, h, tarjeta, monto, cuenta):
    r = client.post(f"/api/v1/tarjetas/{tarjeta}/pagos", headers=h,
                    json={"monto": monto, "fecha": "2026-03-15", "desde_cuenta_id": cuenta})
    assert r.status_code == 201, r.text
    return r.json()


def _score(client, h):
    d = client.get(SCORE, headers=h).json()
    factor = next(f for f in d["factores"] if f["clave"] == "comportamiento_pago")
    return d, factor


def test_sin_pagos_sigue_siendo_supuesto(client, h, preparado):
    d, factor = _score(client, h)
    assert d["comportamiento_supuesto"] is True and d["version_modelo"] == "T25-v2"
    assert factor["categoria"] == "solo_minimo" and factor["subpuntaje"] == 20


@pytest.mark.parametrize("monto,categoria,subpuntaje", [
    (5000, "pago_total", 100), (2000, "mas_del_minimo", 60)])
def test_lo_pagado_decide_la_categoria(client, h, preparado, monto, categoria, subpuntaje):
    cuenta, tarjeta = preparado
    _pagar(client, h, tarjeta, monto, cuenta)
    d, factor = _score(client, h)
    assert d["comportamiento_supuesto"] is False
    assert (factor["categoria"], factor["subpuntaje"]) == (categoria, subpuntaje)


def test_borrar_el_pago_vuelve_al_supuesto(client, h, preparado):
    cuenta, tarjeta = preparado
    p = _pagar(client, h, tarjeta, 5000, cuenta)
    client.delete(f"/api/v1/cuentas/{cuenta}/movimientos/{p['movimiento_id']}", headers=h)
    assert _score(client, h)[0]["comportamiento_supuesto"] is True


def test_con_varias_tarjetas_cuenta_la_peor_y_deben_estar_todas(client, h, preparado):
    cuenta, tarjeta = preparado
    otra = _tarjeta(client, h, "Banamex", 8000)
    _pagar(client, h, tarjeta, 5000, cuenta)
    assert _score(client, h)[0]["comportamiento_supuesto"] is True        # falta la otra
    _pagar(client, h, otra, 3000, cuenta)
    d, factor = _score(client, h)
    assert factor["categoria"] == "mas_del_minimo" and any("Banamex" in s for s in d["supuestos"])


def test_un_pago_tardio_no_activa_el_tope(client, h, preparado, monkeypatch):
    from app.services import fechas
    cuenta, tarjeta = preparado
    # 5 de abril: el ciclo que cortó el 10 de marzo venció el 30 y se paga después
    monkeypatch.setattr(fechas, "hoy_mx", lambda: date(2026, 4, 5))
    r = client.post(f"/api/v1/tarjetas/{tarjeta}/pagos", headers=h,
                    json={"monto": 5000, "fecha": "2026-04-02", "desde_cuenta_id": cuenta})
    assert r.status_code == 201, r.text
    d, factor = _score(client, h)
    assert factor["categoria"] == "solo_minimo" and d["tope_aplicado"] is False
    assert any("fecha límite" in s for s in d["supuestos"])


def test_liquidar_la_tarjeta_no_baja_el_score(client, h, preparado):
    """Abonar de más no es un compromiso mensual: la deuda-ingreso y el flujo libre no empeoran."""
    cuenta, tarjeta = preparado
    antes = _score(client, h)[0]
    _pagar(client, h, tarjeta, 5000, cuenta)
    despues = _score(client, h)[0]
    assert despues["puntaje"] > antes["puntaje"]
    valor = {f["clave"]: f["subpuntaje"] for f in despues["factores"]}
    previo = {f["clave"]: f["subpuntaje"] for f in antes["factores"]}
    for clave in ("relacion_deuda_ingreso", "flujo_libre"):
        assert valor[clave] >= previo[clave]
    # El dinero real sí salió: el balance del mes cuenta el pago completo
    mes = client.get("/api/v1/proyeccion", headers=h).json()["proyeccion"][0]
    assert mes["pagos_tarjetas"] == 5000
