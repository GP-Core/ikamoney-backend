"""Rotación de la llave de cifrado (T53b): descifra con la llave anterior y vuelve a cifrar con la nueva.

    python -m app.rotar_llave --simular                # no escribe: solo cuenta lo que rotaría
    python -m app.rotar_llave --confirmo-respaldo      # rota

Variables: CIFRADO_LLAVE_ANTERIOR (la llave con la que está cifrada la base hoy) y CIFRADO_LLAVE (la nueva).
ANTES de correrla en una base real: la API detenida, respaldo (mysqldump), las DOS llaves guardadas aparte
del respaldo y probarla en una copia. El procedimiento completo está en docs/CIFRADO.md.

Qué hace:
  1. Valida las dos llaves y que sean distintas.
  2. Foto de cada columna (filas, no nulos y suma), leyendo con la llave nueva o, si no, con la anterior.
  3. En UNA transacción (solo DML, sin DDL): cada valor `v1:` que no descifre con la nueva se descifra con la
     anterior y se cifra con la nueva; un valor en claro se cifra con la nueva. Vuelve a leer todo SOLO con la
     nueva, compara con la foto y solo entonces confirma. Si algo no cuadra o un valor no descifra con ninguna
     de las dos, no se confirma nada.
Se puede repetir sin riesgo: lo que ya está con la llave nueva se salta.
Cubre todas las columnas de `COLUMNAS_CIFRADAS`, también las de `cuenta` (que nació cifrada).
"""
import argparse
import sys
from decimal import Decimal
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.core import cifrado
from app.core.cifrado import COLUMNAS_CIFRADAS, PREFIJO, ErrorCifrado
from app.migrar_cifrado import MigracionError


def _tablas() -> dict[str, list[str]]:
    por_tabla: dict[str, list[str]] = {}
    for tabla, columna, _, _ in COLUMNAS_CIFRADAS:
        por_tabla.setdefault(tabla, []).append(columna)
    return por_tabla


def _ctx(tabla: str, columna: str) -> str:
    return f"{tabla}.{columna}"


def _es_cifrado(valor) -> bool:
    return isinstance(valor, str) and valor.startswith(PREFIJO)


def _leer(valor, contexto: str, llaves: tuple[str, ...]) -> Decimal:
    """Lee el valor con la primera llave que lo descifre (o tal cual si está en claro)."""
    if not _es_cifrado(valor):
        return cifrado.a_decimal(valor, contexto)
    for llave in llaves[:-1]:
        try:
            return cifrado.a_decimal(valor, contexto, llave)
        except ErrorCifrado:
            continue
    return cifrado.a_decimal(valor, contexto, llaves[-1])   # si falla, el error dice dónde


def foto(conn: Connection, llaves: tuple[str, ...]) -> dict[str, tuple[int, int, Decimal]]:
    """{'tabla.columna': (filas, no nulos, suma)}: lo que debe seguir igual antes y después."""
    salida = {}
    for tabla, columnas in _tablas().items():
        filas = conn.execute(text(f"SELECT {', '.join(columnas)} FROM {tabla}")).fetchall()
        for i, columna in enumerate(columnas):
            valores = [_leer(f[i], _ctx(tabla, columna), llaves) for f in filas if f[i] is not None]
            salida[_ctx(tabla, columna)] = (len(filas), len(valores), sum(valores, Decimal("0")))
    return salida


def _comparar(antes: dict, despues: dict) -> list[str]:
    return [f"{k}: antes {antes[k]} / después {despues[k]}" for k in antes if antes[k] != despues[k]]


def rotar_filas(conn: Connection, anterior: str, nueva: str, escribir: bool = True) -> int:
    """Pasa cada valor a la llave nueva. Devuelve cuántos valores tocó (o tocaría, con escribir=False)."""
    tocados = 0
    for tabla, columnas in _tablas().items():
        for fila in conn.execute(text(f"SELECT id, {', '.join(columnas)} FROM {tabla}")).fetchall():
            cambios = {}
            for i, columna in enumerate(columnas, start=1):
                valor, ctx = fila[i], _ctx(tabla, columna)
                if valor is None:
                    continue
                if _es_cifrado(valor):
                    try:
                        cifrado.descifrar_texto(valor, ctx, nueva)
                        continue                                   # ya está con la llave nueva
                    except ErrorCifrado:
                        pass
                    try:
                        plano = cifrado.descifrar_texto(valor, ctx, anterior)
                    except ErrorCifrado:
                        raise MigracionError(f"Un valor de {ctx} (id {fila[0]}) no descifra ni con la llave "
                                             "anterior ni con la nueva. No se cambió nada.") from None
                else:
                    plano = cifrado.a_texto(cifrado.a_decimal(valor, ctx), ctx)   # en claro: se cifra
                cambios[columna] = cifrado.cifrar_texto(plano, ctx, nueva)
            if cambios:
                tocados += len(cambios)
                if escribir:
                    asignaciones = ", ".join(f"{c} = :{c}" for c in cambios)
                    conn.execute(text(f"UPDATE {tabla} SET {asignaciones} WHERE id = :id"),
                                 {**cambios, "id": fila[0]})
    return tocados


def validar_llaves(anterior: str, nueva: str) -> None:
    if not anterior:
        raise MigracionError("Falta CIFRADO_LLAVE_ANTERIOR: la llave con la que está cifrada la base hoy.")
    if not nueva:
        raise MigracionError("Falta CIFRADO_LLAVE: la llave nueva.")
    try:
        a, n = cifrado._decodificar_llave(anterior), cifrado._decodificar_llave(nueva)
    except ErrorCifrado as error:
        raise MigracionError(str(error)) from None
    if a == n:
        raise MigracionError("CIFRADO_LLAVE_ANTERIOR y CIFRADO_LLAVE son la misma: no hay nada que rotar.")


def ejecutar(engine: Engine, anterior: str, nueva: str, simular: bool = False) -> int:
    """Rota la base a `nueva`. Devuelve cuántos valores tocó (o tocaría, en simulación)."""
    validar_llaves(anterior, nueva)
    llaves = (nueva, anterior)
    print(f"== ROTAR LLAVE{' · SIMULACIÓN, no se escribe nada' if simular else ''} ==")
    with engine.connect() as conn:
        antes = foto(conn, llaves)
    print("Foto previa (filas, no nulos, suma):")
    for k, v in antes.items():
        print(f"  {k}: {v[0]} filas, {v[1]} con valor, suma {v[2]}")

    if simular:
        with engine.connect() as conn:
            n = rotar_filas(conn, anterior, nueva, escribir=False)
        print(f"Simulación terminada: se rotarían {n} valores.")
        return n

    with engine.begin() as conn:   # una transacción: si algo no cuadra, no se confirma
        n = rotar_filas(conn, anterior, nueva)
        despues = foto(conn, (nueva,))   # ahora TODO debe leerse con la llave nueva
        malas = _comparar(antes, despues)
        if malas:
            raise MigracionError("Las sumas no coinciden, se revierte: " + "; ".join(malas))
    print(f"Listo: {n} valores rotados; conteos y sumas idénticos a los de antes.")
    return n


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--simular", action="store_true", help="no escribe nada")
    ap.add_argument("--confirmo-respaldo", action="store_true",
                    help="confirmo que hay respaldo reciente, la API está detenida y las dos llaves están guardadas aparte")
    args = ap.parse_args(argv)
    if not args.simular and not args.confirmo_respaldo:
        print("Para escribir hace falta --confirmo-respaldo (o usa --simular). Lee docs/CIFRADO.md.",
              file=sys.stderr)
        return 2
    from app.core.config import settings
    from app.core.database import engine
    try:
        ejecutar(engine, settings.cifrado_llave_anterior, settings.cifrado_llave, simular=args.simular)
    except (MigracionError, ErrorCifrado) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
