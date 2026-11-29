"""Dry-run del vencimiento de entregas del portal. No borra salvo doble candado.

Por defecto solo informa. Para borrar hacen falta las dos cosas:

    DELIVERY_EXPIRY_DELETE_ENABLED=1 python3 scripts/delivery_expiry_dry_run.py --apply

``ENVIRONMENT=test`` se niega siempre. ``--ignore-quiet-hours`` permite el
informe durante 16–18 y 22–24 ART y no se puede combinar con ``--apply``.

No hace falta prender ``DELIVERY_EXPIRY_JOB_ENABLED``: eso solo engancha el
reaper. Este script es el camino manual de verificación.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    parser = argparse.ArgumentParser(description="Informe de vencimiento del portal (dry-run por defecto).")
    parser.add_argument("--apply", action="store_true", help="Ocultar filas vencidas y borrar sus objetos. Exige la flag.")
    parser.add_argument("--ignore-quiet-hours", action="store_true",
                        help="Correr el informe dentro de la ventana de silencio. No borra.")
    parser.add_argument("--manifest", default="", help="Ruta opcional para el JSON completo.")
    args = parser.parse_args()
    if args.manifest:
        os.environ["DELIVERY_EXPIRY_MANIFEST_PATH"] = args.manifest
    if args.apply and args.ignore_quiet_hours:
        print("No se borra durante la ventana de silencio del portal.", file=sys.stderr)
        return 2
    if args.apply and os.environ.get("DELIVERY_EXPIRY_DELETE_ENABLED", "").strip().lower() not in {"1", "true", "yes", "on"}:
        print("DELIVERY_EXPIRY_DELETE_ENABLED no está activa. No se borró nada.", file=sys.stderr)
        return 2

    from delivery_expiry import run_expiry_job
    report = run_expiry_job(
        source="manual", apply=args.apply, ignore_quiet_hours=args.ignore_quiet_hours and not args.apply,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("status") in {"refused_test_environment", "inventory_failed", "blocked"}:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
