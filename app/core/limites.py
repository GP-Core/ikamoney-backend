"""Límite de intentos en memoria (H-02): login, registro, recuperación de contraseña y borrado de cuenta.

Ventana deslizante por clave. Vive en la memoria del proceso: la API corre con un solo proceso de uvicorn y
un reinicio solo libera bloqueos, cosa que un atacante no puede provocar. Con más de un proceso habría que
pasarlo a una tabla o a Redis.

Las claves se guardan como SHA-256 (un correo de 10 MB no ocupa 10 MB) y como mucho `maximo` marcas por clave.
"""
import hashlib
import math
import threading
import time
from dataclasses import dataclass

from app.core.errores import ApiError


@dataclass(frozen=True)
class Regla:
    nombre: str
    maximo: int       # intentos que caben en la ventana
    ventana_s: int


# Por correo: la defensa principal contra adivinar una contraseña. Cuenta exista o no el correo.
LOGIN_CORREO = Regla("login-correo", 5, 15 * 60)
RECUPERAR_CORREO = Regla("recuperar-correo", 3, 60 * 60)
CUENTA_ELIMINAR = Regla("cuenta-eliminar", 5, 15 * 60)   # por usuario
# Freno de apoyo al cupo de lecturas con IA (H-04): que fallos repetidos no gasten cuota. Por usuario.
EXTRAER_USUARIO = Regla("extraer-usuario", 3, 10 * 60)
# Por IP: solo un freno general. Detrás del proxy de Vercel muchos usuarios comparten la IP que ve la API,
# así que los topes son holgados: no deben alcanzarse con tráfico normal (ver docs/AUTH.md).
LOGIN_IP = Regla("login-ip", 100, 15 * 60)
REGISTRO_IP = Regla("registro-ip", 20, 60 * 60)
RECUPERAR_IP = Regla("recuperar-ip", 30, 60 * 60)
RESTABLECER_IP = Regla("restablecer-ip", 30, 15 * 60)

_MAX_CLAVES = 50_000   # tope de memoria: pasado esto se barren las vencidas y luego las más antiguas

_reloj = time.monotonic   # las pruebas lo sustituyen para no esperar
_lock = threading.Lock()  # los handlers síncronos corren en un pool de hilos
_eventos: dict[str, tuple[int, list[float]]] = {}   # clave -> (ventana_s, marcas de tiempo ascendentes)


def _clave(regla: Regla, valor: str) -> str:
    return f"{regla.nombre}:{hashlib.sha256(valor.encode()).hexdigest()}"


def _vigentes(marcas: list[float], ahora: float, ventana_s: int) -> list[float]:
    return [t for t in marcas if ahora - t < ventana_s]


def _barrer(ahora: float) -> None:
    for k in [k for k, (v, m) in _eventos.items() if not m or ahora - m[-1] >= v]:
        del _eventos[k]
    exceso = len(_eventos) - _MAX_CLAVES
    if exceso > 0:
        for k, _ in sorted(_eventos.items(), key=lambda kv: kv[1][1][-1])[: exceso + _MAX_CLAVES // 10]:
            del _eventos[k]


def bloqueo(regla: Regla, valor: str) -> int:
    """Segundos que faltan para poder intentar otra vez; 0 si no está bloqueado."""
    clave = _clave(regla, valor)
    with _lock:
        ahora = _reloj()
        ventana, marcas = _eventos.get(clave, (regla.ventana_s, []))
        marcas = _vigentes(marcas, ahora, ventana)
        if not marcas:
            _eventos.pop(clave, None)
            return 0
        _eventos[clave] = (ventana, marcas)
        if len(marcas) < regla.maximo:
            return 0
        # Se libera cuando sale de la ventana el evento que deja el conteo por debajo del máximo.
        return max(1, math.ceil(marcas[-regla.maximo] + ventana - ahora))


def fallo(regla: Regla, valor: str) -> None:
    """Registra un intento (un fallo, o cualquier intento en las reglas que cuentan todos)."""
    clave = _clave(regla, valor)
    with _lock:
        ahora = _reloj()
        _, marcas = _eventos.get(clave, (regla.ventana_s, []))
        marcas = _vigentes(marcas, ahora, regla.ventana_s)
        marcas.append(ahora)
        _eventos[clave] = (regla.ventana_s, marcas[-regla.maximo:])
        if len(_eventos) > _MAX_CLAVES:
            _barrer(ahora)


def limpiar(regla: Regla, valor: str) -> None:
    with _lock:
        _eventos.pop(_clave(regla, valor), None)


def reiniciar_todo() -> None:
    """Solo para las pruebas: que un contador no pase de una prueba a otra."""
    with _lock:
        _eventos.clear()


def demasiados_intentos(segundos: int) -> ApiError:
    minutos = max(1, math.ceil(segundos / 60))
    unidad = "minuto" if minutos == 1 else "minutos"
    return ApiError(429, "DEMASIADOS_INTENTOS",
                    f"Hiciste demasiados intentos. Espera {minutos} {unidad} e inténtalo de nuevo.",
                    cabeceras={"Retry-After": str(segundos)})


def exigir_libre(regla: Regla, valor: str) -> None:
    """429 si la clave está bloqueada. No registra nada."""
    segundos = bloqueo(regla, valor)
    if segundos:
        raise demasiados_intentos(segundos)


def consumir(regla: Regla, valor: str) -> None:
    """429 si está bloqueada; si no, cuenta este intento."""
    exigir_libre(regla, valor)
    fallo(regla, valor)
