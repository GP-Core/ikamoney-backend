"""Atajo de compatibilidad: la cuenta demo ahora vive en `app/seed_demo.py`.

La versión anterior de este archivo llamaba a la API por HTTP (y leía /openapi.json, que no existe en
producción) y solo cargaba el perfil mínimo de T25. Este atajo mantiene vivo el comando de siempre:

    Get-Content seed_demo.py -Raw | docker compose exec -T api python - [--reiniciar] [--token]

pero lo recomendado es llamar al módulo directamente (ver README, sección "Cuenta demo"):

    docker compose exec api python -m app.seed_demo [--reiniciar] [--token]
"""
import sys

from app.seed_demo import main

sys.exit(main(sys.argv[1:]))
