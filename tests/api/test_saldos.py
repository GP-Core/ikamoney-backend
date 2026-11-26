"""Saldos reales (docs/SALDOS.md): lo que se registra con una cuenta mueve su saldo y llega a
Balance sin contarse dos veces. "Hoy" es el 15 de marzo de 2026 (conftest)."""
import pytest

from app.services import saldos
from tests.conftest import DEUDA, TARJETA

CUENTAS = "/api/v1/cuentas"
MOVS = "/api/v1/movimientos"
HOY = "2026-03-15"


@pytest.fixture
def debito(client, h):
    return _cuenta(client, h, tipo="debito", nombre="Nómina", saldo=10000)


@pytest.fixture
def credito(client, h):
    r = client.post("/api/v1/tarjetas", json=TARJETA, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _cuenta(client, h, tipo="debito", nombre="Cuenta", saldo=1000):
    r = client.post(CUENTAS, json={"tipo": tipo, "nombre": nombre, "saldo_disponible": saldo}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _saldo(client, h, cuenta_id):
    c = client.get(f"{CUENTAS}/{cuenta_id}", headers=h).json()
    return c["saldo_actual"] if c["tipo"] == "credito" else c["saldo_disponible"]


def _gasto(client, h, cat, cuenta, monto=500, fecha=HOY, frecuencia="unico", espera=201):
    r = client.post(MOVS, headers=h, json={
        "tipo": "gasto", "concepto": "Súper", "monto": monto, "fecha": fecha, "categoria_id": cat,
        "clase": "variable" if frecuencia == "unico" else "fijo", "frecuencia": frecuencia,
        "cuenta_id": cuenta})
    assert r.status_code == espera, r.text
    return r.json()


def _en_cuenta(client, h, cuenta, **datos):
    base = {"fecha": HOY, "descripcion": "Movimiento", "monto": 100, "tipo": "cargo"}
    r = client.post(f"{CUENTAS}/{cuenta}/movimientos", headers=h, json={**base, **datos})
    assert r.status_code == 201, r.text
    return r.json()


def _movimientos(client, h, cuenta):
    return client.get(f"{CUENTAS}/{cuenta}/movimientos", headers=h).json()["movimientos"]


def _del_mes(client, h):
    return client.get(MOVS, headers=h).json()


def _proyeccion(client, h, **params):
    r = client.get("/api/v1/proyeccion", headers=h, params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------- regla pura
@pytest.mark.parametrize("credito,tipo,esperado", [
    (False, "abono", 100), (False, "cargo", -100), (True, "cargo", 100), (True, "interes", 100),
    (True, "comision", 100), (True, "pago", -100), (True, "mensualidad_msi", 0),
])
def test_cambio_de_saldo(credito, tipo, esperado):
    assert saldos.cambio_de_saldo(credito, tipo, 100) == esperado


# ------------------------------------------------------ ingresos y gastos
def test_un_gasto_con_cuenta_baja_el_saldo_y_aparece_en_la_cuenta(client, h, cat, debito):
    g = _gasto(client, h, cat, debito)
    assert g["saldo_cuenta"] == 9500 and g["cuenta_nombre"] == "Nómina"
    assert _saldo(client, h, debito) == 9500
    m = _movimientos(client, h, debito)
    assert [(x["tipo"], x["monto"], x["en_balance"]) for x in m] == [("cargo", 500, True)]


def test_editar_y_borrar_el_gasto_deshacen_su_efecto(client, h, cat, debito):
    otra = _cuenta(client, h, tipo="efectivo", saldo=1000)
    g = _gasto(client, h, cat, debito)
    r = client.put(f"{MOVS}/{g['id']}", json={"monto": 600}, headers=h)
    assert r.status_code == 200 and _saldo(client, h, debito) == 9400
    client.put(f"{MOVS}/{g['id']}", json={"cuenta_id": otra}, headers=h)
    assert (_saldo(client, h, debito), _saldo(client, h, otra)) == (10000, 400)
    assert client.delete(f"{MOVS}/{g['id']}", headers=h).status_code == 200
    assert _saldo(client, h, otra) == 1000 and _movimientos(client, h, otra) == []


@pytest.mark.parametrize("cambio", [{"fecha": "2026-03-20"}, {"activo": False}])
def test_lo_futuro_o_inactivo_no_mueve_el_saldo(client, h, cat, debito, cambio):
    g = _gasto(client, h, cat, debito)
    client.put(f"{MOVS}/{g['id']}", json=cambio, headers=h)
    assert _saldo(client, h, debito) == 10000


def test_gasto_con_fecha_futura_no_toca_el_saldo(client, h, cat, debito):
    _gasto(client, h, cat, debito, fecha="2026-03-20")
    assert _saldo(client, h, debito) == 10000


def test_un_ingreso_con_cuenta_sube_el_saldo(client, h, debito):
    r = client.post(MOVS, headers=h, json={"tipo": "ingreso", "concepto": "Venta", "monto": 300,
                                           "fecha": HOY, "cuenta_id": debito})
    assert r.status_code == 201 and _saldo(client, h, debito) == 10300


def test_compra_con_tarjeta_sube_la_deuda_y_no_es_gasto_del_mes(client, h, cat, credito):
    r = _gasto(client, h, cat, credito, monto=1000)
    assert r["registrado_como"] == "compra_tarjeta" and r["id"].startswith("compra-")
    assert _saldo(client, h, credito) == 6000
    assert _del_mes(client, h)["totales"]["gastos"] == 0


def test_suscripcion_con_tarjeta_se_rechaza(client, h, cat, credito):
    r = _gasto(client, h, cat, credito, frecuencia="mensual", espera=422)
    assert r["codigo"] == "TARJETA_RECURRENTE" and _saldo(client, h, credito) == 5000


def test_cuenta_ajena_responde_404(client, h, h2, cat, debito):
    _gasto(client, h2, cat, debito, espera=404)


# ----------------------------------------------------- desde las cuentas
def test_cargo_en_debito_crea_su_gasto(client, h, cat, debito):
    m = _en_cuenta(client, h, debito, monto=250, categoria_id=cat)
    assert m["en_balance"] and m["saldo_cuenta"] == 9750
    assert _del_mes(client, h)["totales"]["gastos_variables"] == 250
    r = client.delete(f"{CUENTAS}/{debito}/movimientos/{m['id']}", headers=h)
    assert r.status_code == 200 and _saldo(client, h, debito) == 10000
    assert _del_mes(client, h)["movimientos"] == []


def test_cargo_en_debito_sin_categoria(client, h, debito):
    r = client.post(f"{CUENTAS}/{debito}/movimientos", headers=h,
                    json={"fecha": HOY, "descripcion": "X", "monto": 10, "tipo": "cargo"})
    assert r.status_code == 422 and r.json()["codigo"] == "CATEGORIA_REQUERIDA"


def test_cambiar_de_cargo_a_abono_cambia_gasto_por_ingreso(client, h, cat, debito):
    m = _en_cuenta(client, h, debito, monto=100, categoria_id=cat)
    r = client.put(f"{CUENTAS}/{debito}/movimientos/{m['id']}", json={"tipo": "abono"}, headers=h)
    assert r.status_code == 200 and r.json()["ingreso_id"] and r.json()["gasto_id"] is None
    assert _saldo(client, h, debito) == 10100
    totales = _del_mes(client, h)["totales"]
    assert (totales["ingresos"], totales["gastos"]) == (100, 0)


def test_la_mensualidad_msi_no_mueve_la_tarjeta(client, h, credito):
    _en_cuenta(client, h, credito, tipo="mensualidad_msi", monto=1000)
    assert _saldo(client, h, credito) == 5000


def test_borrar_la_cuenta_conserva_sus_gastos_en_balance(client, h, cat, debito):
    _gasto(client, h, cat, debito)
    r = client.delete(f"{CUENTAS}/{debito}", headers=h)
    assert r.json()["gastos_desligados"] == 1
    items = _del_mes(client, h)["movimientos"]
    assert len(items) == 1 and items[0]["cuenta_id"] is None


# ------------------------------------------------------------ proyección
def test_la_proyeccion_no_cuenta_dos_veces_lo_ya_pagado(client, h, cat, debito):
    antes = _proyeccion(client, h)
    _gasto(client, h, cat, debito, monto=500)
    despues = _proyeccion(client, h)
    s = despues["supuestos"]
    assert (s["ahorro_en_cuentas"], s["reflejado_en_cuentas"], s["ahorro_inicial"]) == (9500, 500, 10000)
    assert despues["proyeccion"][0]["acumulado"] == 9500          # no 9000
    assert antes["supuestos"]["ahorro_en_cuentas"] == 10000


def test_con_ahorro_enviado_tambien_se_suma_lo_reflejado(client, h, cat, debito):
    _gasto(client, h, cat, debito, monto=500)
    s = _proyeccion(client, h, ahorro_inicial=2000)["supuestos"]
    assert (s["ahorro_en_cuentas"], s["ahorro_inicial"]) == (2000, 2500)


# ----------------------------------------------------------------- pagos
def _pagar(client, h, recurso, id_, monto, desde, espera=201):
    r = client.post(f"/api/v1/{recurso}/{id_}/pagos", headers=h,
                    json={"monto": monto, "fecha": HOY, "desde_cuenta_id": desde})
    assert r.status_code == espera, r.text
    return r.json()


def test_pagar_la_tarjeta_baja_los_dos_saldos_y_se_puede_deshacer(client, h, debito, credito):
    p = _pagar(client, h, "tarjetas", credito, 1200, debito)
    assert (p["saldo_origen"], p["saldo_deuda"]) == (8800, 3800)
    tarjeta = client.get(f"/api/v1/tarjetas/{credito}", headers=h).json()
    assert tarjeta["pagado_mes"] == 1200
    assert _del_mes(client, h)["totales"]["gastos"] == 0            # no es gasto

    r = client.delete(f"{CUENTAS}/{debito}/movimientos/{p['movimiento_id']}", headers=h)
    assert r.status_code == 200
    assert (_saldo(client, h, debito), _saldo(client, h, credito)) == (10000, 5000)
    assert _movimientos(client, h, credito) == []


def test_la_proyeccion_cuenta_el_pago_hecho_una_sola_vez(client, h, debito, credito):
    antes = _proyeccion(client, h)["proyeccion"][0]
    _pagar(client, h, "tarjetas", credito, 1000, debito)
    mes = _proyeccion(client, h)["proyeccion"][0]
    assert mes["pagos_tarjetas"] == 1000                            # lo que se pagó este mes
    assert mes["acumulado"] == pytest.approx(9000, abs=0.01)
    assert antes["acumulado"] == pytest.approx(10000 - antes["pagos_tarjetas"], abs=0.01)


def test_no_se_puede_pagar_de_mas_ni_desde_una_tarjeta(client, h, debito, credito):
    assert _pagar(client, h, "tarjetas", credito, 6000, debito, 422)["codigo"] == "PAGO_MAYOR_QUE_SALDO"
    assert _pagar(client, h, "tarjetas", credito, 100, credito, 422)["codigo"] == "ORIGEN_NO_VALIDO"


def test_pagar_un_prestamo_descuenta_el_interes_del_mes(client, h, debito):
    d = client.post("/api/v1/deudas", json={**DEUDA, "saldo_actual": 12000, "tasa_anual": 12},
                    headers=h).json()
    p = _pagar(client, h, "deudas", d["id"], 1000, debito)
    assert (p["aplicado"], p["saldo_deuda"]) == (880, 11120)        # 120 de interés
    segundo = _pagar(client, h, "deudas", d["id"], 500, debito)
    assert segundo["aplicado"] == 500                               # el interés del mes ya se cubrió
    client.delete(f"{CUENTAS}/{debito}/movimientos/{segundo['movimiento_id']}", headers=h)
    client.delete(f"{CUENTAS}/{debito}/movimientos/{p['movimiento_id']}", headers=h)
    assert client.get(f"/api/v1/deudas/{d['id']}", headers=h).json()["saldo_actual"] == 12000


def test_un_pago_no_se_edita(client, h, debito, credito):
    p = _pagar(client, h, "tarjetas", credito, 100, debito)
    r = client.put(f"{CUENTAS}/{debito}/movimientos/{p['movimiento_id']}", json={"monto": 5}, headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "PAGO_NO_EDITABLE"


# ------------------------------------------------------------ recurrentes
def _marcar(client, h, id_, fecha="2026-03-01", espera=201, **datos):
    r = client.post(f"{MOVS}/{id_}/ocurrencias", headers=h, json={"ocurrencia": fecha, **datos})
    assert r.status_code == espera, r.text
    return r.json()


def test_ya_lo_pague_mueve_el_saldo_sin_duplicar_el_gasto(client, h, cat, debito):
    renta = _gasto(client, h, cat, debito, monto=3000, fecha="2026-01-01", frecuencia="mensual")
    assert _saldo(client, h, debito) == 10000                       # lo recurrente no mueve solo
    o = _marcar(client, h, renta["id"])
    assert o["saldo_cuenta"] == 7000
    mes = _del_mes(client, h)
    assert mes["totales"]["gastos_fijos"] == 3000 and mes["movimientos"][0]["pagado"]
    assert _marcar(client, h, renta["id"], espera=409)["codigo"] == "YA_REGISTRADO"
    assert _proyeccion(client, h)["proyeccion"][0]["acumulado"] == 7000

    r = client.delete(f"{MOVS}/{renta['id']}/ocurrencias/2026-03-01", headers=h)
    assert r.status_code == 200 and _saldo(client, h, debito) == 10000


def test_el_monto_real_manda_en_balance(client, h, cat, debito):
    luz = _gasto(client, h, cat, debito, monto=400, fecha="2026-01-05", frecuencia="mensual")
    _marcar(client, h, luz["id"], fecha="2026-03-05", monto=460)
    item = _del_mes(client, h)["movimientos"][0]
    assert (item["monto"], item["monto_planeado"]) == (460, 400)
    assert _proyeccion(client, h)["proyeccion"][0]["gastos_fijos"] == 460


@pytest.mark.parametrize("fecha,codigo", [("2026-03-02", "OCURRENCIA_INVALIDA"),
                                          ("2026-04-01", "OCURRENCIA_FUTURA")])
def test_ocurrencia_invalida(client, h, cat, debito, fecha, codigo):
    renta = _gasto(client, h, cat, debito, fecha="2026-01-01", frecuencia="mensual")
    assert _marcar(client, h, renta["id"], fecha=fecha, espera=422)["codigo"] == codigo


def test_borrar_un_recurrente_conserva_lo_pagado(client, h, cat, debito):
    renta = _gasto(client, h, cat, debito, monto=3000, fecha="2026-01-01", frecuencia="mensual")
    _marcar(client, h, renta["id"])
    client.delete(f"{MOVS}/{renta['id']}", headers=h)
    assert _saldo(client, h, debito) == 7000 and len(_movimientos(client, h, debito)) == 1


def test_borrar_la_cuenta_de_usuario_con_todo_ligado(client, h, cat, debito, credito):
    _gasto(client, h, cat, debito)
    _pagar(client, h, "tarjetas", credito, 100, debito)
    from app.models import Usuario
    from app.schemas.cuenta import CuentaEliminar
    from app.services import cuenta
    from app.core.seguridad import hash_contrasena
    from tests.conftest import TestSession
    with TestSession() as db:
        u = db.get(Usuario, 1)
        u.contrasena_hash = hash_contrasena("Contrasena123")
        db.commit()
        cuenta.eliminar(db, u, CuentaEliminar(contrasena="Contrasena123"))
        assert db.query(Usuario).count() == 0


# --------------------------------------------------------- estado de cuenta
def test_el_estado_de_cuenta_absorbe_lo_capturado_a_mano(client, h, credito):
    m = _en_cuenta(client, h, credito, monto=300, fecha="2026-03-05")
    assert _saldo(client, h, credito) == 5300
    r = client.post("/api/v1/estados-cuenta/confirmar", headers=h, json={
        "claveConfirmacion": "11111111-1111-1111-1111-111111111111",
        "destino": {"tipo": "existente", "tarjetaId": credito}, "fechaCorte": "2026-03-10",
        "tarjeta": {"saldoActual": 5300}})
    assert r.status_code == 201, r.text
    assert client.delete(f"{CUENTAS}/{credito}/movimientos/{m['id']}", headers=h).status_code == 200
    assert _saldo(client, h, credito) == 5300          # el estado manda


def test_un_unico_con_fecha_futura_se_marca_cuando_llega(client, h, cat, debito, monkeypatch):
    from datetime import date

    from app.services import fechas

    g = _gasto(client, h, cat, debito, monto=500, fecha="2026-03-20")
    antes = _marcar(client, h, g["id"], fecha="2026-03-20", espera=422)
    assert antes["codigo"] == "OCURRENCIA_FUTURA" and _saldo(client, h, debito) == 10000

    monkeypatch.setattr(fechas, "hoy_mx", lambda: date(2026, 3, 22))
    assert _marcar(client, h, g["id"], fecha="2026-03-20", monto=550)["saldo_cuenta"] == 9450
    item = _del_mes(client, h)["movimientos"][0]
    assert item["pagado"] and item["monto"] == 550
    assert _marcar(client, h, g["id"], fecha="2026-03-20", espera=409)["codigo"] == "YA_REGISTRADO"
    client.delete(f"{MOVS}/{g['id']}", headers=h)
    assert _saldo(client, h, debito) == 10000
