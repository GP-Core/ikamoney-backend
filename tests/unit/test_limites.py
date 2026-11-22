"""Límite de intentos en memoria (H-02)."""
import pytest

from app.core import limites
from app.core.errores import ApiError
from app.core.limites import Regla

REGLA = Regla("prueba", 3, 100)


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def reloj(monkeypatch):
    r = Reloj()
    monkeypatch.setattr(limites, "_reloj", r)
    return r


def test_sin_intentos_no_hay_bloqueo(reloj):
    assert limites.bloqueo(REGLA, "a") == 0


def test_bloquea_al_llegar_al_maximo_y_dice_cuanto_falta(reloj):
    for _ in range(2):
        limites.fallo(REGLA, "a")
    assert limites.bloqueo(REGLA, "a") == 0          # 2 de 3: aún cabe uno
    limites.fallo(REGLA, "a")
    assert limites.bloqueo(REGLA, "a") == 100        # 3 de 3: la ventana completa
    reloj.t += 30
    assert limites.bloqueo(REGLA, "a") == 70


def test_se_libera_al_vencer_la_ventana(reloj):
    for _ in range(3):
        limites.fallo(REGLA, "a")
    reloj.t += 100
    assert limites.bloqueo(REGLA, "a") == 0


def test_ventana_deslizante_libera_cuando_sale_el_evento_que_importa(reloj):
    limites.fallo(REGLA, "a")          # t=1000
    reloj.t += 60
    limites.fallo(REGLA, "a")          # t=1060
    limites.fallo(REGLA, "a")          # t=1060 -> bloqueado
    assert limites.bloqueo(REGLA, "a") == 40     # sale el de t=1000 a los 100 s y baja a 2 de 3
    reloj.t += 40
    assert limites.bloqueo(REGLA, "a") == 0


def test_cada_clave_y_cada_regla_cuentan_aparte(reloj):
    for _ in range(3):
        limites.fallo(REGLA, "a")
    assert limites.bloqueo(REGLA, "b") == 0
    assert limites.bloqueo(Regla("otra", 3, 100), "a") == 0


def test_limpiar_libera(reloj):
    for _ in range(3):
        limites.fallo(REGLA, "a")
    limites.limpiar(REGLA, "a")
    assert limites.bloqueo(REGLA, "a") == 0


def test_reiniciar_todo(reloj):
    for _ in range(3):
        limites.fallo(REGLA, "a")
    limites.reiniciar_todo()
    assert limites.bloqueo(REGLA, "a") == 0


def test_exigir_libre_lanza_429_con_retry_after(reloj):
    for _ in range(3):
        limites.fallo(REGLA, "a")
    with pytest.raises(ApiError) as e:
        limites.exigir_libre(REGLA, "a")
    assert e.value.status == 429 and e.value.codigo == "DEMASIADOS_INTENTOS"
    assert e.value.cabeceras == {"Retry-After": "100"}
    assert "2 minutos" in e.value.mensaje          # 100 s se redondea hacia arriba


def test_mensaje_en_singular(reloj):
    assert "1 minuto " in limites.demasiados_intentos(40).mensaje
    assert "15 minutos" in limites.demasiados_intentos(900).mensaje


def test_consumir_cuenta_cada_intento_y_bloquea_al_pasarse(reloj):
    for _ in range(3):
        limites.consumir(REGLA, "a")
    with pytest.raises(ApiError):
        limites.consumir(REGLA, "a")


def test_los_intentos_bloqueados_no_extienden_el_bloqueo(reloj):
    for _ in range(3):
        limites.consumir(REGLA, "a")
    for _ in range(10):
        with pytest.raises(ApiError):
            limites.consumir(REGLA, "a")
    reloj.t += 100
    assert limites.bloqueo(REGLA, "a") == 0


def test_una_clave_enorme_no_se_guarda_tal_cual(reloj):
    limites.fallo(REGLA, "x" * 5_000_000)
    assert all(len(k) < 200 for k in limites._eventos)


def test_topes_de_memoria(reloj, monkeypatch):
    monkeypatch.setattr(limites, "_MAX_CLAVES", 100)
    for i in range(500):
        reloj.t += 0.01
        limites.fallo(REGLA, f"correo{i}")
    assert len(limites._eventos) <= 101
    assert limites.bloqueo(REGLA, "correo499") == 0      # la más reciente se conserva
    for _ in range(2):
        limites.fallo(REGLA, "correo499")
    assert limites.bloqueo(REGLA, "correo499") > 0


def test_pocas_marcas_por_clave(reloj):
    for _ in range(50):
        limites.fallo(REGLA, "a")
    assert len(next(iter(limites._eventos.values()))[1]) == REGLA.maximo
