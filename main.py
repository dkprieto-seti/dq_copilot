"""Punto de entrada de la Cloud Function (2.ª generación, HTTP).

Invocación (Cloud Scheduler o manual). El dominio es obligatorio y acepta el
código, el nombre o la carpeta de Terraform:

    POST  {"dominio": "polizas", "usar_ia": true}
    GET   ?dominio=2

Sin dominio, o con uno inexistente, responde con la lista de dominios disponibles.
"""
from __future__ import annotations

import logging

import functions_framework

from dq_copilot import DominioNoEncontrado, ParametrosEjecucion, construir_copiloto

logging.basicConfig(level=logging.INFO)
_copiloto = None  # se reutiliza entre invocaciones de la misma instancia


def _obtener_copiloto():
    global _copiloto
    if _copiloto is None:
        _copiloto = construir_copiloto()
    return _copiloto


def _leer_parametros(request) -> dict:
    cuerpo = request.get_json(silent=True) or {}
    args = request.args or {}
    dominio = cuerpo.get("dominio") or args.get("dominio")
    usar_ia = cuerpo.get("usar_ia", str(args.get("usar_ia", "true")).lower() != "false")
    return {"dominio": None if dominio in (None, "") else str(dominio), "usar_ia": bool(usar_ia)}


@functions_framework.http
def dq_copilot(request):
    prm = _leer_parametros(request)
    copiloto = _obtener_copiloto()
    if not prm["dominio"]:
        return {"error": "Debe indicar el parámetro 'dominio'.",
                "dominios_disponibles": [d.nombre for d in copiloto.repo.listar_dominios()]}, 400
    try:
        reporte = copiloto.ejecutar(ParametrosEjecucion(**prm))
    except DominioNoEncontrado as e:
        return {"error": str(e), "dominios_disponibles": e.disponibles}, 404
    except Exception as e:  # el detalle queda en Cloud Logging
        logging.exception("Fallo en DQ Copilot para dominio %s", prm["dominio"])
        return {"error": f"Error interno: {e}"}, 500
    claves = ("run_id", "dominio", "vista", "estado", "apto_para_promocion", "metricas", "yaml", "reporte")
    # 200 aun con reglas inválidas: el detalle va en el reporte y bloquea la promoción.
    return {k: reporte[k] for k in claves}, 200
