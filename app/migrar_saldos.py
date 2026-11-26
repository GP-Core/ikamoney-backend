"""Agrega a una base que ya existe las columnas de los saldos reales (docs/SALDOS.md).

    python -m app.migrar_saldos            # aplica lo que falte
    python -m app.migrar_saldos --simular  # solo muestra las sentencias

No borra ni cambia datos y se puede correr varias veces. Los movimientos que ya existían quedan con
`afecta_saldo = 0`: nunca movieron un saldo, así que editarlos o borrarlos tampoco lo hará.
En una base nueva no hace falta: `db/schema.sql` y `app.crear_tablas` ya crean estas columnas.
"""
import argparse

from sqlalchemy import inspect, text

from app.core.database import engine

# (tabla, columna, definición, restricción que la acompaña)
COLUMNAS = (
    ("ingreso", "cuenta_id", "BIGINT UNSIGNED NULL",
     "CONSTRAINT fk_ingreso_cuenta FOREIGN KEY (cuenta_id) REFERENCES cuenta (id) ON DELETE SET NULL"),
    ("gasto", "cuenta_id", "BIGINT UNSIGNED NULL",
     "CONSTRAINT fk_gasto_cuenta FOREIGN KEY (cuenta_id) REFERENCES cuenta (id) ON DELETE SET NULL"),
    ("movimiento", "afecta_saldo", "TINYINT(1) NOT NULL DEFAULT 0", None),
    ("movimiento", "gasto_id", "BIGINT UNSIGNED NULL",
     "CONSTRAINT fk_mov_gasto FOREIGN KEY (gasto_id) REFERENCES gasto (id) ON DELETE SET NULL"),
    ("movimiento", "ingreso_id", "BIGINT UNSIGNED NULL",
     "CONSTRAINT fk_mov_ingreso FOREIGN KEY (ingreso_id) REFERENCES ingreso (id) ON DELETE SET NULL"),
    ("movimiento", "ocurrencia", "DATE NULL", None),
    ("movimiento", "deuda_id", "BIGINT UNSIGNED NULL",
     "CONSTRAINT fk_mov_deuda FOREIGN KEY (deuda_id) REFERENCES deuda (id) ON DELETE SET NULL"),
    ("movimiento", "par_id", "BIGINT UNSIGNED NULL",
     "CONSTRAINT fk_mov_par FOREIGN KEY (par_id) REFERENCES movimiento (id) ON DELETE SET NULL"),
    ("movimiento", "aplicado", "VARCHAR(96) NULL", None),
)
UNICOS = (
    ("movimiento", "uq_mov_gasto_ocurrencia", "gasto_id, ocurrencia"),
    ("movimiento", "uq_mov_ingreso_ocurrencia", "ingreso_id, ocurrencia"),
)


def sentencias(inspector) -> list[str]:
    """Lo que falta en la base, en orden."""
    salida = []
    for tabla, columna, definicion, restriccion in COLUMNAS:
        if columna in {c["name"] for c in inspector.get_columns(tabla)}:
            continue
        sql = f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}"
        salida.append(f"{sql}, ADD {restriccion}" if restriccion else sql)
    for tabla, nombre, columnas in UNICOS:
        existentes = {u["name"] for u in inspector.get_unique_constraints(tabla)}
        existentes |= {i["name"] for i in inspector.get_indexes(tabla)}
        if nombre not in existentes:
            salida.append(f"ALTER TABLE {tabla} ADD CONSTRAINT {nombre} UNIQUE ({columnas})")
    return salida


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simular", action="store_true", help="muestra las sentencias sin aplicarlas")
    args = parser.parse_args()
    pendientes = sentencias(inspect(engine))
    if not pendientes:
        print("La base ya tiene las columnas de saldos: no hay nada que hacer.")
        return
    for sql in pendientes:
        print(sql + ";")
        if not args.simular:
            with engine.begin() as conexion:
                conexion.execute(text(sql))
    print(f"{len(pendientes)} cambios {'por aplicar' if args.simular else 'aplicados'}.")


if __name__ == "__main__":
    main()
