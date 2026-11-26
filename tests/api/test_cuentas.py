"""/api/v1/cuentas: débito, ahorro, efectivo, monedero… y su aislamiento por usuario."""
import pytest

URL = "/api/v1/cuentas"
DEBITO = {"tipo": "debito", "nombre": "Nómina BBVA", "banco": "BBVA", "ultimos_4": "4321", "saldo_disponible": 8500}


def crear(client, h, **cambios):
    r = client.post(URL, json={**DEBITO, **cambios}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_requiere_token(client):
    assert client.get(URL).status_code == 401
    assert client.post(URL, json=DEBITO).status_code == 401


def test_crear_cuenta_de_debito(client, h):
    c = crear(client, h)
    assert c == {"id": c["id"], "tipo": "debito", "nombre": "Nómina BBVA", "banco": "BBVA", "ultimos_4": "4321",
                 "activa": True, "saldo_disponible": 8500.0, "limite_credito": None, "saldo_actual": None}


def test_efectivo_solo_necesita_tipo_y_nombre(client, h):
    r = client.post(URL, json={"tipo": "efectivo", "nombre": "Cartera"}, headers=h)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["banco"] is None and c["ultimos_4"] is None and c["saldo_disponible"] == 0.0 and c["activa"] is True


def test_el_credito_se_registra_en_tarjetas(client, h):
    r = client.post(URL, json={**DEBITO, "tipo": "credito"}, headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "USAR_TARJETAS"
    assert r.json()["campos"][0]["campo"] == "tipo"


@pytest.mark.parametrize("cuerpo,campo", [
    ({"tipo": "cripto"}, "tipo"),
    ({"nombre": ""}, "nombre"),
    ({"nombre": "x" * 61}, "nombre"),
    ({"ultimos_4": "123"}, "ultimos_4"),
    ({"ultimos_4": "4111111111111111"}, "ultimos_4"),    # jamás el número completo
    ({"saldo_disponible": -1}, "saldo_disponible"),
    ({"usuario_id": 99}, "usuario_id"),                   # el dueño sale del token, no del cuerpo
])
def test_datos_invalidos(client, h, cuerpo, campo):
    r = client.post(URL, json={**DEBITO, **cuerpo}, headers=h)
    assert r.status_code == 422
    assert campo in [e["campo"] for e in r.json()["campos"]]


def test_listar_incluye_tarjetas_y_filtra(client, h, tarjeta):
    d = crear(client, h)
    crear(client, h, tipo="efectivo", nombre="Cartera", activa=False)
    todas = client.get(URL, headers=h).json()
    assert [c["tipo"] for c in todas] == ["credito", "debito", "efectivo"]
    credito = todas[0]
    assert credito["id"] == tarjeta["id"] and credito["limite_credito"] == 20000.0
    assert credito["saldo_actual"] == 5000.0 and credito["saldo_disponible"] is None
    assert [c["id"] for c in client.get(URL, params={"tipo": "debito"}, headers=h).json()] == [d["id"]]
    assert [c["tipo"] for c in client.get(URL, params={"activa": "false"}, headers=h).json()] == ["efectivo"]


def test_detalle_de_una_tarjeta_como_cuenta(client, h, tarjeta):
    r = client.get(f"{URL}/{tarjeta['id']}", headers=h)
    assert r.status_code == 200 and r.json()["tipo"] == "credito" and r.json()["nombre"] == "BBVA Azul"


def test_editar_cambia_solo_lo_enviado(client, h):
    c = crear(client, h)
    r = client.put(f"{URL}/{c['id']}", json={"saldo_disponible": 9000, "activa": False}, headers=h)
    assert r.status_code == 200
    assert r.json()["saldo_disponible"] == 9000.0 and r.json()["activa"] is False
    assert r.json()["nombre"] == "Nómina BBVA"


@pytest.mark.parametrize("cuerpo", [{}, {"tipo": "ahorro"}, {"nombre": None}, {"activa": None}])
def test_editar_invalido(client, h, cuerpo):
    c = crear(client, h)
    assert client.put(f"{URL}/{c['id']}", json=cuerpo, headers=h).status_code == 422


def test_las_tarjetas_no_se_editan_ni_se_borran_desde_cuentas(client, h, tarjeta):
    r = client.put(f"{URL}/{tarjeta['id']}", json={"nombre": "Otra"}, headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "USAR_TARJETAS"
    r = client.delete(f"{URL}/{tarjeta['id']}", headers=h)
    assert r.status_code == 422 and r.json()["codigo"] == "USAR_TARJETAS"
    assert client.get(f"/api/v1/tarjetas/{tarjeta['id']}", headers=h).status_code == 200


def test_eliminar_borra_sus_movimientos(client, h):
    c = crear(client, h)
    for monto in (100, 200):
        r = client.post(f"{URL}/{c['id']}/movimientos", headers=h,
                        json={"fecha": "2026-03-10", "descripcion": "Abono", "monto": monto, "tipo": "abono"})
        assert r.status_code == 201
    r = client.delete(f"{URL}/{c['id']}", headers=h)
    assert r.status_code == 200 and r.json() == {"id": c["id"], "eliminado": True, "movimientos_eliminados": 2,
                                                 "gastos_desligados": 2}
    assert client.get(f"{URL}/{c['id']}", headers=h).status_code == 404


# ---------------------------------------------------------------- aislamiento
def test_la_cuenta_de_otro_usuario_no_existe(client, h, h2):
    c = crear(client, h)
    for metodo, cuerpo in (("get", None), ("put", {"nombre": "Robada"}), ("delete", None)):
        r = getattr(client, metodo)(f"{URL}/{c['id']}", headers=h2, **({"json": cuerpo} if cuerpo else {}))
        assert r.status_code == 404 and r.json()["codigo"] == "CUENTA_NO_ENCONTRADA", metodo
    assert client.get(URL, headers=h2).json() == []
    assert client.get(f"{URL}/{c['id']}", headers=h).json()["nombre"] == "Nómina BBVA"   # intacta


def test_la_tarjeta_de_otro_usuario_no_aparece_como_cuenta(client, h, h2, tarjeta):
    assert client.get(f"{URL}/{tarjeta['id']}", headers=h2).status_code == 404
    assert client.get(URL, headers=h2).json() == []


def test_cuenta_inexistente(client, h):
    r = client.get(f"{URL}/9999", headers=h)
    assert r.status_code == 404 and r.json()["codigo"] == "CUENTA_NO_ENCONTRADA"
