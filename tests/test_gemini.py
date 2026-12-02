from dq_copilot.gemini import INSTRUCCIONES_SISTEMA, construir_prompt, generar_regla_compleja
from tests.dobles import COLUMNAS, LLMFalso, regla

R = regla(nom_regla="no-nulo-condicional", campo="NUM_POLIZA", dimension="COMPLETITUD",
          descripcion="El campo es obligatorio excepto cuando el tipo de pago sea Ajuste",
          observaciones="Aplica desde 2024")


def test_prompt_incluye_contexto_y_convenciones():
    p = construir_prompt(R, COLUMNAS, [{"descripcion": "ej", "campo": "X", "sql_expression": "X > 0"}])
    assert "VW_POLIZAS" in p and "TIPO_PAGO (STRING)" in p and "SQL: X > 0" in p
    assert "CAMPO_CONSOLIDACION): NUM_POLIZA" in p and "Aplica desde 2024" in p
    assert "COALESCE" in INSTRUCCIONES_SISTEMA


def test_row_condition_con_ignore_null_false():
    t = generar_regla_compleja(R, COLUMNAS, LLMFalso({
        "tipo_expectativa": "ROW_CONDITION", "confianza": 0.5, "explicacion": "x",
        "sql_expression": "COALESCE(UPPER(TRIM(TIPO_PAGO)) = 'AJUSTE', FALSE) OR NUM_POLIZA IS NOT NULL"}), [])
    assert t.valida and t.ignore_null is False and t.dimension == "COMPLETENESS"
    assert "Confianza baja" in t.advertencias[0]


def test_table_condition_y_no_traducible():
    t = generar_regla_compleja(R, COLUMNAS, LLMFalso({"tipo_expectativa": "TABLE_CONDITION",
                                                      "sql_expression": "COUNT(*) > 0", "confianza": 0.9}), [])
    assert t.expectativa == "tableConditionExpectation" and t.ignore_null is None
    t = generar_regla_compleja(R, COLUMNAS, LLMFalso({"tipo_expectativa": "NO_TRADUCIBLE", "sql_expression": "",
                                                      "explicacion": "falta la columna"}), [])
    assert not t.valida and "falta la columna" in t.errores[0]


def test_sql_assertion_y_contexto_de_columnas():
    from dq_copilot.modelos import Columna

    cols = [Columna("DES_ESTADO", "STRING", atributo="Estado de la póliza", valores_conocidos=["Vigente", "Anulada"]),
            Columna("NUM_POLIZA", "STRING")]
    p = construir_prompt(R, cols, [{"descripcion": "suma", "campo": "X", "sql_statement": "SELECT 1 FROM ${data()}"}])
    assert "DES_ESTADO (STRING): Estado de la póliza | valores conocidos: Vigente, Anulada" in p
    assert "SQL_ASSERTION: SELECT 1 FROM ${data()}" in p
    t = generar_regla_compleja(R, cols, LLMFalso({
        "tipo_expectativa": "SQL_ASSERTION", "sql_expression": "", "confianza": 0.9, "explicacion": "grupo",
        "sql_statement": "SELECT NUM_POLIZA FROM ${data()} GROUP BY NUM_POLIZA HAVING COUNT(*) > 1;"}), [])
    assert t.valida and t.expectativa == "sqlAssertion"
    assert t.parametros_expectativa == {"sqlStatement": "SELECT NUM_POLIZA FROM ${data()} GROUP BY NUM_POLIZA HAVING COUNT(*) > 1"}
