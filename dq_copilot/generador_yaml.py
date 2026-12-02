"""Consolidación de reglas técnicas en el YAML que consume Terraform.

Sigue la estructura de Automatizacion/rules/<dominio>/<dominio>.yaml, que
rules_file_parsing.tf lee con yamldecode:

    #
    # Reglas dominio de polizas
    #
    samplingPercent: 100
    rowFilter:
    rules:
      - column: NUM_POLIZA
        dimension: COMPLETENESS
        name: no-nulo
        description: ...
        threshold: 1.0
        non_null_expectation: {}

Un archivo por dominio; la vista evaluada (VW_<DOMINIO>) la arma Terraform a
partir del nombre del archivo, por eso no va dentro del YAML.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import yaml

from .modelos import ReglaTecnica, sin_tildes


def nombre_regla(tecnica: ReglaTecnica) -> str:
    """NOM_REGLA del Excel normalizado: minúsculas, números y guiones, inicia con letra, máx. 63."""
    base = sin_tildes(tecnica.regla.nom_regla or tecnica.regla.cod_regla or "regla").lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    if not base or not base[0].isalpha():
        base = f"r-{base}"
    return base[:63].rstrip("-")


def regla_a_dict(tecnica: ReglaTecnica, umbral_defecto: float) -> dict[str, Any]:
    regla = tecnica.regla
    d: dict[str, Any] = {}
    sin_columna = tecnica.expectativa in ("tableConditionExpectation", "sqlAssertion")
    if tecnica.columna and not sin_columna:
        d["column"] = tecnica.columna
    d["dimension"] = tecnica.dimension
    d["name"] = nombre_regla(tecnica)
    d["description"] = " ".join((regla.descripcion or "").split())[:1024]
    if tecnica.ignore_null is not None:
        d["ignore_null"] = tecnica.ignore_null
    if not sin_columna:  # tableCondition y sqlAssertion no admiten threshold
        d["threshold"] = float(regla.threshold if regla.threshold is not None else umbral_defecto)
    d[tecnica.expectativa] = dict(tecnica.parametros_expectativa)
    return d


def construir_spec(reglas: list[ReglaTecnica], umbral_defecto: float = 1.0,
                   sampling_percent: int = 100) -> dict[str, Any]:
    return {
        "samplingPercent": sampling_percent,
        "rowFilter": None,
        "rules": [regla_a_dict(r, umbral_defecto) for r in reglas],
    }


class _Dumper(yaml.SafeDumper):
    pass


def _texto(dumper, valor: str):
    estilo = "|" if "\n" in valor else None  # SQL multilínea legible
    return dumper.represent_scalar("tag:yaml.org,2002:str", valor, style=estilo)


def _nulo(dumper, _):
    return dumper.represent_scalar("tag:yaml.org,2002:null", "")  # "rowFilter:" como en los archivos actuales


_Dumper.add_representer(str, _texto)
_Dumper.add_representer(type(None), _nulo)


class _Indentado(_Dumper):
    def increase_indent(self, flow=False, indentless=False):  # listas indentadas como en los YAML actuales
        return super().increase_indent(flow, False)


def serializar_yaml(spec: dict[str, Any], dominio: str, vista: str, run_id: str) -> str:
    encabezado = (
        "#\n"
        f"# Reglas dominio de {dominio}\n"
        f"# Vista: {vista}\n"
        f"# Generado por DQ Copilot (ejecución {run_id}, "
        f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}). Requiere revisión humana.\n"
        "#\n"
    )
    cuerpo = yaml.dump(spec, Dumper=_Indentado, sort_keys=False, allow_unicode=True, width=200)
    return encabezado + cuerpo
