import yaml

from dq_copilot.generador_yaml import construir_spec, nombre_regla, serializar_yaml
from dq_copilot.modelos import ReglaTecnica
from tests.dobles import regla


def test_nombre_es_nom_regla_normalizado():
    t = ReglaTecnica(regla=regla(nom_regla="Va-Lista Opción"), origen="catalogo", expectativa="x")
    assert nombre_regla(t) == "va-lista-opcion"


def test_estructura_igual_a_terraform():
    no_nulo = ReglaTecnica(regla=regla(umbral=98), origen="catalogo", expectativa="non_null_expectation",
                           dimension="COMPLETENESS", columna="NUM_POLIZA")
    lista = ReglaTecnica(regla=regla(nom_regla="lista-referencia", descripcion="Lista (A, B)"), origen="catalogo",
                         expectativa="set_expectation", dimension="VALIDITY", columna="NOM_POLIZA",
                         ignore_null=True, parametros_expectativa={"values": ["A", "B"]})
    compleja = ReglaTecnica(regla=regla(nom_regla="va-origen", descripcion="Si...", umbral=None), origen="gemini",
                            expectativa="rowConditionExpectation", dimension="VALIDITY", columna="TIPO_PAGO",
                            ignore_null=False, parametros_expectativa={"sqlExpression": "A = 1\nOR B IS NULL"})
    tabla = ReglaTecnica(regla=regla(nom_regla="va-total"), origen="gemini", expectativa="tableConditionExpectation",
                         dimension="VOLUME", columna="NUM_POLIZA", parametros_expectativa={"sqlExpression": "COUNT(*) > 0"})
    texto = serializar_yaml(construir_spec([no_nulo, lista, compleja, tabla]), "polizas", "p.d.VW_POLIZAS", "run1")

    assert texto.startswith("#\n# Reglas dominio de polizas\n")
    assert "\nrowFilter:\n" in texto and "\nrules:\n  - column: NUM_POLIZA\n" in texto
    assert "sqlExpression: |-\n" in texto  # SQL multilínea legible
    datos = yaml.safe_load(texto)
    assert datos["samplingPercent"] == 100 and datos["rowFilter"] is None
    r1, r2, r3, r4 = datos["rules"]
    assert list(r1) == ["column", "dimension", "name", "description", "threshold", "non_null_expectation"]
    assert r1["threshold"] == 0.98 and r1["non_null_expectation"] == {}
    assert r2["ignore_null"] is True and r2["set_expectation"] == {"values": ["A", "B"]}
    assert r3["threshold"] == 1.0 and r3["rowConditionExpectation"]["sqlExpression"] == "A = 1\nOR B IS NULL"
    assert "threshold" not in r4 and "column" not in r4


def test_sql_assertion_sin_threshold_ni_columna():
    t = ReglaTecnica(regla=regla(nom_regla="va-porc-partipante"), origen="gemini", expectativa="sqlAssertion",
                     columna="NUM_POLIZA", parametros_expectativa={"sqlStatement": "SELECT 1 FROM ${data()}"})
    d = yaml.safe_load(serializar_yaml(construir_spec([t]), "polizas", "v", "r"))["rules"][0]
    assert d["sqlAssertion"] == {"sqlStatement": "SELECT 1 FROM ${data()}"}
    assert "threshold" not in d and "column" not in d
