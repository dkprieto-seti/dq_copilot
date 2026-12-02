"""Ejecución por consola.

    python -m dq_copilot.cli --listar-dominios
    python -m dq_copilot.cli --dominio polizas --salida-local ./salida
    python -m dq_copilot.cli --dominio 2 --sin-ia
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import DominioNoEncontrado, ParametrosEjecucion, construir_copiloto
from .config import Config


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DQ Copilot: genera rules/<dominio>/<dominio>.yaml para un dominio")
    ap.add_argument("--dominio", help="Código, nombre ('Pólizas') o carpeta ('polizas') del dominio")
    ap.add_argument("--sin-ia", action="store_true", help="Solo catálogo; no invoca Gemini")
    ap.add_argument("--sin-dry-run", action="store_true", help="Omitir el dry run en BigQuery")
    ap.add_argument("--salida-local", help="Escribir en este directorio en lugar de Cloud Storage")
    ap.add_argument("--listar-dominios", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    copiloto = construir_copiloto(Config(), args.salida_local)
    if args.listar_dominios:
        for d in copiloto.repo.listar_dominios():
            print(f"{d.codigo:>3}  {d.nombre:<28} carpeta={d.slug:<26} estado={d.estado}")
        return 0
    if not args.dominio:
        ap.error("--dominio es obligatorio")
    try:
        reporte = copiloto.ejecutar(
            ParametrosEjecucion(
                dominio=args.dominio,
                usar_ia=not args.sin_ia,
                validar_dry_run=False if args.sin_dry_run else None,
            )
        )
    except DominioNoEncontrado as e:
        print(str(e), file=sys.stderr)
        return 2
    print(json.dumps({k: reporte[k] for k in ("run_id", "estado", "apto_para_promocion", "metricas", "yaml", "reporte")},
                     ensure_ascii=False, indent=2))
    return 0 if reporte["estado"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
