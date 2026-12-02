import json
import os

import pytest
import yaml

from dq_copilot.catalogo import CatalogoPlantillas
from dq_copilot.config import Config
from dq_copilot.orquestador import CopilotoDQ, DominioNoEncontrado, ParametrosEjecucion
from tests.dobles import AlmacenamientoMemoria, LLMFalso, RepoFalso, regla

RUTA = os.path.join(os.path.dirname(__file__), "..", "catalogo", "catalogo_base.yaml")
RESPUESTA_OK = {
    "tipo_expectativa": "ROW_CONDITION",
    "sql_expression": "DES_CONDICION_PARTICIPANTE <> 'Inválido' OR VAL_PORCENTAJE_INVALIDEZ IS NOT NULL",
    "columnas_usadas": ["DES_CONDICION_PARTICIPANTE", "VAL_PORCENTAJE_INVALIDEZ"],
    "explicacion": "Implicación A -> B",
    "confianza": 0.95,
}


def armar(reglas, llm=None, **repo_kw):
    repo = RepoFalso(reglas, **repo_kw)
    almac = AlmacenamientoMemoria()
    llamadas = []

    def fabrica():
        llamadas.append(1)
        return llm

    config = Config(proyecto="asu-data-dev", entorno="dev", validar_dry_run=True)
    cop = CopilotoDQ(config, repo, CatalogoPlantillas.cargar(RUTA), almac, fabrica_llm=fabrica if llm else None)
    return cop, repo, almac, llamadas


def reglas_polizas():
    return [
        regla("R1", "no-nulo", "El campo no puede estar vacio o ser nulo", "NUM_POLIZA"),
        regla("R2", "lista-referencia", "Valida los valores de la lista de referencia (CC , TI, RCN)",
              "COD_TIPO_DOCUMENTO", "VALIDEZ", umbral=95),
        regla("R3", "va-porc-invalidez",
              "Si la condición del participante es Inválido, el porcentaje de invalidez no puede ser nulo",
              "VAL_PORCENTAJE_INVALIDEZ", "VALIDEZ"),
        regla("R1", "no-nulo", "no puede ser nulo", "NUM_DOCUMENTO", dominio="Clientes"),
    ]


def archivo(almac, sufijo):
    return next(v for k, v in almac.archivos.items() if k.endswith(sufijo))


@pytest.mark.parametrize("valor", ["polizas", "Pólizas", "2", "POLIZAS"])
def test_dominio_por_codigo_nombre_o_carpeta(valor):
    cop, repo, almac, _ = armar(reglas_polizas(), LLMFalso(RESPUESTA_OK))
    rep = cop.ejecutar(ParametrosEjecucion(dominio=valor))
    assert rep["dominio"] == "Pólizas" and rep["metricas"]["reglas_total"] == 3  # Clientes no se procesa
    assert repo.vistas_consultadas == ["asu-data-dev.gcp_ds_asu_zona_consumo_interno_dominio_polizas_dev.VW_POLIZAS"]
    assert any(k.endswith("/rules/polizas/polizas.yaml") for k in almac.archivos)


def test_flujo_hibrido_genera_yaml_de_terraform():
    llm = LLMFalso(RESPUESTA_OK)
    cop, _, almac, _ = armar(reglas_polizas(), llm)
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))

    assert rep["estado"] == "OK" and rep["apto_para_promocion"] is True
    assert rep["metricas"]["reglas_catalogo"] == 2 and rep["metricas"]["reglas_gemini"] == 1
    assert len(llm.prompts) == 1
    datos = yaml.safe_load(archivo(almac, "polizas.yaml"))
    assert [r["name"] for r in datos["rules"]] == ["no-nulo", "lista-referencia", "va-porc-invalidez"]
    assert datos["rules"][1] == {
        "column": "COD_TIPO_DOCUMENTO", "dimension": "VALIDITY", "name": "lista-referencia",
        "description": "Valida los valores de la lista de referencia (CC , TI, RCN)", "ignore_null": True,
        "threshold": 0.95, "set_expectation": {"values": ["CC", "TI", "RCN"]}}
    assert datos["rules"][2]["rowConditionExpectation"]["sqlExpression"] == RESPUESTA_OK["sql_expression"]
    reporte = json.loads(archivo(almac, "reporte.json"))
    assert reporte["reglas"][0]["campo_consolidacion"] == "NUM_POLIZA"


def test_no_invoca_gemini_si_todo_es_estandar():
    cop, _, _, llamadas = armar(reglas_polizas()[:2], LLMFalso(RESPUESTA_OK))
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    assert llamadas == [] and rep["metricas"]["porcentaje_sin_ia"] == 100.0


def test_regla_invalida_se_excluye_y_bloquea_promocion():
    cop, _, almac, _ = armar(reglas_polizas(), LLMFalso(dict(RESPUESTA_OK, sql_expression="COLUMNA_INVENTADA > 0")))
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    assert rep["estado"] == "CON_ERRORES" and rep["apto_para_promocion"] is False
    assert len(yaml.safe_load(archivo(almac, "polizas.yaml"))["rules"]) == 2


def test_atributo_sin_campo_consolidacion():
    reglas = reglas_polizas()[:1] + [regla("R1", "no-nulo", campo=None, cod_atributo=2099)]
    cop, _, _, _ = armar(reglas)
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    assert "no tiene CAMPO_CONSOLIDACION" in rep["reglas"][1]["errores"][0]


def test_sin_ia_y_error_de_gemini():
    cop, _, _, llamadas = armar(reglas_polizas(), LLMFalso(RESPUESTA_OK))
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas", usar_ia=False))
    assert llamadas == [] and rep["metricas"]["reglas_invalidas"] == 1
    cop, _, _, _ = armar(reglas_polizas(), LLMFalso(error=RuntimeError("cuota")))
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    assert rep["metricas"]["reglas_validas"] == 2


def test_dominio_inexistente_o_sin_reglas():
    cop, _, _, _ = armar(reglas_polizas())
    with pytest.raises(DominioNoEncontrado) as e:
        cop.ejecutar(ParametrosEjecucion(dominio="Nomina"))
    assert "Pólizas" in e.value.disponibles
    with pytest.raises(DominioNoEncontrado, match="no tiene reglas"):
        cop.ejecutar(ParametrosEjecucion(dominio="novedades_no_valorables"))


def test_vista_inexistente():
    cop, _, almac, _ = armar(reglas_polizas()[:1], columnas=[])
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    assert rep["estado"] == "FALLIDO" and not any(k.endswith(".yaml") for k in almac.archivos)


def test_lista_se_concilia_con_la_vista():
    reglas = [regla("R2", "va-lista-origen", "Valores que puede tomar: fallecimiento, vejez", "NOM_POLIZA", "VALIDEZ")]
    cop, repo, almac, _ = armar(reglas)
    repo.valores = {"NOM_POLIZA": ["Fallecimiento", "Vejez"]}
    cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    regla_yaml = yaml.safe_load(archivo(almac, "polizas.yaml"))["rules"][0]
    assert regla_yaml["set_expectation"]["values"] == ["Fallecimiento", "Vejez"]


class LLMLento(LLMFalso):
    def generar(self, prompt):
        import time
        time.sleep(0.3)
        return super().generar(prompt)


def test_gemini_en_paralelo_conserva_orden_y_recibe_contexto():
    import time

    complejas = [regla(f"R{i}", f"va-compleja-{i}", "Si el tipo de pago es X, el campo es obligatorio",
                       "VAL_PORCENTAJE_INVALIDEZ", "VALIDEZ", cod_atributo=2100 + i) for i in range(6)]
    lista = regla("R2", "va-estado", "Valores que puede tomar: Vigente, Anulada", "NOM_POLIZA", "VALIDEZ")
    llm = LLMLento(RESPUESTA_OK)
    cop, _, almac, _ = armar([lista] + complejas, llm)
    inicio = time.monotonic()
    rep = cop.ejecutar(ParametrosEjecucion(dominio="polizas"))
    assert time.monotonic() - inicio < 1.2  # 6 llamadas de 0.3 s en secuencia tardarían 1.8 s
    assert [r["nom_regla"] for r in rep["reglas"]] == ["va-estado"] + [f"va-compleja-{i}" for i in range(6)]
    assert rep["metricas"]["reglas_gemini"] == 6 and rep["estado"] == "OK"
    assert "NOM_POLIZA (STRING): Atributo 2001 | valores conocidos: Vigente, Anulada" in llm.prompts[0]


def test_concurrencia_uno_es_secuencial():
    from dataclasses import replace

    cop, _, _, _ = armar(reglas_polizas(), LLMFalso(RESPUESTA_OK))
    cop.config = replace(cop.config, concurrencia_gemini=1, concurrencia_bigquery=1)
    assert cop.ejecutar(ParametrosEjecucion(dominio="polizas"))["estado"] == "OK"
