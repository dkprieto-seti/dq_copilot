from unittest import mock

import pytest

pytest.importorskip("google.cloud.bigquery")

from dq_copilot.config import Config  # noqa: E402
from dq_copilot.modelos import Dominio  # noqa: E402
from dq_copilot.repositorio import RepositorioBigQuery  # noqa: E402


def repo_con(filas):
    consultas = []
    cliente = mock.MagicMock()
    cliente.query.side_effect = lambda sql, job_config=None: consultas.append(sql) or mock.MagicMock(
        result=lambda: filas)
    return RepositorioBigQuery(Config(), cliente=cliente), consultas


def test_reglas_normaliza_float_antes_de_particionar():
    fila = {"COD_DOMINIO": 2, "NOM_DOMINIO": "Pólizas", "COD_ATRIBUTO": 2001, "NOM_ATRIBUTO": "Número póliza",
            "COD_REGLA": "R1", "NOM_REGLA": "no-nulo", "DIMENSION": "COMPLETITUD", "DES_REGLA": "No nulo",
            "UMBRAL": 100.0, "ESTADO_REGLA": 2, "OBSERVACIONES": None, "CRITICIDAD": "Alto",
            "TABLA_CONSOLIDACION": "TBL_POLIZA_SEGUROS", "CAMPO_CONSOLIDACION": " NUM_POLIZA "}
    repo, consultas = repo_con([fila])
    reglas = repo.leer_reglas(Dominio(2, "Pólizas"))
    sql = consultas[0]
    # TBL_REGLAS_CALIDAD trae COD_DOMINIO, COD_ATRIBUTO y ESTADO_REGLA como FLOAT64.
    for col in ("COD_DOMINIO", "COD_ATRIBUTO", "ESTADO_REGLA"):
        assert f"SAFE_CAST({col} AS INT64)   AS {col}" in sql or f"SAFE_CAST({col} AS INT64)  AS {col}" in sql
    assert "FROM reglas_base" in sql
    assert reglas[0].campo == "NUM_POLIZA" and reglas[0].threshold == 1.0
    assert reglas[0].dataset == "gcp_ds_asu_zona_consumo_interno_dominio_polizas_dev"
    assert reglas[0].tabla == "VW_POLIZAS"


def test_listar_dominios_acepta_codigo_float():
    repo, _ = repo_con([{"COD_DOMINIO": 2.0, "NOM_DOMINIO": "Pólizas", "DES_ESTADO_DOMINIO": "productivo"}])
    assert repo.resolver_dominio("polizas").codigo == 2
