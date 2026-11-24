"""T53b: rotar la llave de cifrado conserva los datos, es repetible y no confirma nada si algo no cuadra."""
import base64

import pytest
from sqlalchemy import text

from app import rotar_llave
from app.core import cifrado
from app.core.cifrado import PREFIJO
from app.core.config import settings
from app.migrar_cifrado import MigracionError
from tests.conftest import DEUDA, TARJETA, TestSession, test_engine

NUEVA = base64.urlsafe_b64encode(b"n" * 32).decode()


@pytest.fixture
def anterior():
    return settings.cifrado_llave   # con la que escribe la API en las pruebas


def _crudo(tabla, columna):
    with TestSession() as db:
        return [r[0] for r in db.execute(text(f"SELECT {columna} FROM {tabla} ORDER BY id"))]


def _llenar(client, h):
    t = client.post("/api/v1/tarjetas", json=TARJETA, headers=h).json()
    client.post("/api/v1/msi", headers=h, json={"tarjeta_id": t["id"], "descripcion": "Laptop",
                                                "monto_original": 12000, "num_mensualidades": 12,
                                                "fecha_compra": "2026-01-10"})
    client.post("/api/v1/deudas", json=DEUDA, headers=h)
    client.post("/api/v1/deudas", json={**DEUDA, "nombre": "Sin pago", "pago_mensual": None}, headers=h)
    client.post("/api/v1/movimientos", headers=h, json={
        "tipo": "ingreso", "concepto": "Sueldo", "monto": 20000, "frecuencia": "mensual",
        "fecha": "2026-03-01"})


def _respuestas(client, h):
    return {ruta: client.get(f"/api/v1/{ruta}", headers=h).json()
            for ruta in ("tarjetas", "msi", "deudas", "score", "proyeccion?meses=12", "priorizador")}


def test_tras_rotar_la_api_responde_igual_con_la_llave_nueva(client, h, anterior, monkeypatch):
    _llenar(client, h)
    antes = _respuestas(client, h)
    viejos = _crudo("tarjeta", "saldo_actual")

    n = rotar_llave.ejecutar(test_engine, anterior, NUEVA)

    assert n > 0
    nuevos = _crudo("tarjeta", "saldo_actual")
    assert nuevos != viejos and all(v.startswith(PREFIJO) for v in nuevos)
    monkeypatch.setattr(settings, "cifrado_llave", NUEVA)   # el servidor reinicia con la llave nueva
    assert _respuestas(client, h) == antes


def test_la_llave_anterior_ya_no_descifra(client, h, anterior):
    _llenar(client, h)
    rotar_llave.ejecutar(test_engine, anterior, NUEVA)
    valor = _crudo("tarjeta", "limite_credito")[0]
    with pytest.raises(cifrado.ErrorCifrado):
        cifrado.descifrar_texto(valor, "tarjeta.limite_credito", anterior)
    assert cifrado.descifrar_texto(valor, "tarjeta.limite_credito", NUEVA)


def test_rota_todas_las_columnas_cifradas_incluida_cuenta(client, h, anterior):
    _llenar(client, h)
    client.post("/api/v1/cuentas", headers=h, json={"nombre": "Débito", "tipo": "debito",
                                                    "saldo_disponible": 1500})
    rotar_llave.ejecutar(test_engine, anterior, NUEVA)
    for tabla, columna, _, _ in cifrado.COLUMNAS_CIFRADAS:
        for valor in _crudo(tabla, columna):
            if valor is not None:
                cifrado.descifrar_texto(valor, f"{tabla}.{columna}", NUEVA)   # no lanza: está con la nueva


def test_repetirla_no_cambia_nada(client, h, anterior):
    _llenar(client, h)
    rotar_llave.ejecutar(test_engine, anterior, NUEVA)
    despues = _crudo("deuda", "saldo_actual")
    assert rotar_llave.ejecutar(test_engine, anterior, NUEVA) == 0
    assert _crudo("deuda", "saldo_actual") == despues


def test_la_simulacion_no_escribe(client, h, anterior):
    _llenar(client, h)
    antes = _crudo("tarjeta", "saldo_actual")
    n = rotar_llave.ejecutar(test_engine, anterior, NUEVA, simular=True)
    assert n > 0 and _crudo("tarjeta", "saldo_actual") == antes


def test_un_valor_en_claro_se_cifra_con_la_nueva(client, h, anterior):
    _llenar(client, h)
    with test_engine.begin() as c:
        c.execute(text("UPDATE deuda SET saldo_actual = '777.00'"))
    rotar_llave.ejecutar(test_engine, anterior, NUEVA)
    valor = _crudo("deuda", "saldo_actual")[0]
    assert valor.startswith(PREFIJO)
    assert cifrado.descifrar_texto(valor, "deuda.saldo_actual", NUEVA) == "777.00"


def test_si_un_valor_no_descifra_con_ninguna_llave_no_se_confirma_nada(client, h, anterior):
    _llenar(client, h)
    otra = base64.urlsafe_b64encode(b"x" * 32).decode()
    ajeno = cifrado.cifrar_texto("1.00", "tarjeta.saldo_actual", otra)
    with test_engine.begin() as c:
        c.execute(text("UPDATE tarjeta SET saldo_actual = :v"), {"v": ajeno})
    antes = {t: _crudo(t, "monto_original") for t in ("deuda", "plan_msi")}
    with pytest.raises(cifrado.ErrorCifrado):
        rotar_llave.ejecutar(test_engine, anterior, NUEVA)   # la foto previa ya no puede leer ese valor
    assert {t: _crudo(t, "monto_original") for t in ("deuda", "plan_msi")} == antes


def test_si_las_sumas_no_cuadran_se_revierte(client, h, anterior, monkeypatch):
    _llenar(client, h)
    antes = _crudo("deuda", "saldo_actual")
    original = rotar_llave.rotar_filas

    def mal(conn, a, n, escribir=True):
        total = original(conn, a, n, escribir)
        conn.execute(text("UPDATE deuda SET saldo_actual = :v"),
                     {"v": cifrado.cifrar_texto("1.00", "deuda.saldo_actual", n)})   # corrompe un monto
        return total

    monkeypatch.setattr(rotar_llave, "rotar_filas", mal)
    with pytest.raises(MigracionError, match="sumas"):
        rotar_llave.ejecutar(test_engine, anterior, NUEVA)
    assert _crudo("deuda", "saldo_actual") == antes   # nada se confirmó


@pytest.mark.parametrize("vieja,nueva,mensaje", [
    ("", NUEVA, "ANTERIOR"),
    ("llave-anterior", "", "CIFRADO_LLAVE"),
    ("no es base64 válido!!", NUEVA, "base64"),
])
def test_llaves_ausentes_o_invalidas(client, vieja, nueva, mensaje):
    with pytest.raises(MigracionError, match=mensaje):
        rotar_llave.ejecutar(test_engine, vieja, nueva)


def test_la_misma_llave_no_se_rota(client, anterior):
    with pytest.raises(MigracionError, match="misma"):
        rotar_llave.ejecutar(test_engine, anterior, anterior)


def test_el_comando_exige_confirmar_el_respaldo(capsys):
    assert rotar_llave.main([]) == 2
    assert "--confirmo-respaldo" in capsys.readouterr().err
