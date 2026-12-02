from dq_copilot.modelos import ReglaTecnica
from dq_copilot.validador import identificadores_no_reconocidos, validar_dry_run, validar_estatico
from tests.dobles import COLUMNAS, RepoFalso, regla


def tecnica(sql, columna=None, dimension="CONSISTENCY", expectativa="rowConditionExpectation"):
    return ReglaTecnica(regla=regla(campo=columna), origen="gemini", expectativa=expectativa,
                        parametros_expectativa={"sqlExpression": sql}, dimension=dimension, columna=columna)


def test_expresiones_reales_del_equipo_son_validas():
    for sql in [
        "DES_CONDICION_PARTICIPANTE <> 'Inválido' OR VAL_PORCENTAJE_INVALIDEZ IS NOT NULL",
        "(SAFE.PARSE_DATE('%Y-%m-%d', CAST(DAT_FECHA_DICTAMEN AS STRING)) IS NOT NULL) OR DAT_FECHA_DICTAMEN IS NULL",
        "REGEXP_CONTAINS(NUM_DOCUMENTO, r'^[A-ZÑ.,-1234567890&\\s(\\)]+$')",
        "COALESCE(UPPER(TRIM(TIPO_PAGO)) IN ('AJUSTE', 'REINTEGRO'), FALSE) OR NULLIF(TRIM(NUM_POLIZA), '') IS NOT NULL",
        "LENGTH(`NUM_DOCUMENTO`) >= 5 AND LENGTH(`NUM_DOCUMENTO`) <= 18",
    ]:
        assert identificadores_no_reconocidos(sql, COLUMNAS) == [], sql


def test_columna_inexistente():
    t = tecnica("COLUMNA_FANTASMA IS NOT NULL")
    validar_estatico(t, COLUMNAS)
    assert "COLUMNA_FANTASMA" in t.errores[0]


def test_bloquea_sql_peligroso():
    t = tecnica("VAL_IBL > 0; DROP TABLE x")
    validar_estatico(t, COLUMNAS)
    assert any("';'" in e for e in t.errores) and any("DROP" in e for e in t.errores)


def test_palabra_prohibida_dentro_de_literal_esta_permitida():
    t = tecnica("DES_CONDICION_PARTICIPANTE <> 'DELETE FROM'")
    validar_estatico(t, COLUMNAS)
    assert t.errores == []


def test_campo_consolidacion_debe_existir_en_la_vista():
    t = tecnica("VAL_IBL IS NOT NULL", columna="NO_EXISTE", dimension="OTRA")
    validar_estatico(t, COLUMNAS)
    assert len(t.errores) == 2


def test_dry_run_contra_la_vista():
    repo = RepoFalso([], errores_dry_run={"VAL_IBL > 'x'": "No matching signature"})
    ok = tecnica("VAL_IBL IS NULL")
    validar_dry_run(ok, repo)
    assert ok.errores == []
    assert "FROM `asu-data-dev.gcp_ds_asu_zona_consumo_interno_dominio_polizas_dev.VW_POLIZAS`" in repo.consultas_dry_run[0]
    malo = tecnica("VAL_IBL > 'x'")
    validar_dry_run(malo, repo)
    assert "No matching signature" in malo.errores[0]


def test_is_not_distinct_from_y_extract_son_validos():
    t = tecnica("UPPER(TRIM(NUM_POLIZA)) IS NOT DISTINCT FROM UPPER(TRIM(NUM_DOCUMENTO)) "
                "AND EXTRACT(YEAR FROM SAFE_CAST(DAT_FECHA_DICTAMEN AS DATE)) > 1900")
    validar_estatico(t, COLUMNAS)
    assert t.errores == []


def asercion(sql):
    return ReglaTecnica(regla=regla(), origen="gemini", expectativa="sqlAssertion",
                        parametros_expectativa={"sqlStatement": sql}, dimension="VALIDITY")


def test_sql_assertion_valida_y_dry_run():
    t = asercion("SELECT NUM_POLIZA FROM ${data()} GROUP BY NUM_POLIZA HAVING SUM(SAFE_CAST(VAL_IBL AS NUMERIC)) <> 100")
    validar_estatico(t, COLUMNAS)
    assert t.errores == []
    repo = RepoFalso([])
    validar_dry_run(t, repo)
    assert "FROM `asu-data-dev.gcp_ds_asu_zona_consumo_interno_dominio_polizas_dev.VW_POLIZAS` GROUP BY" in \
        repo.consultas_dry_run[0]


def test_sql_assertion_no_puede_leer_otras_tablas():
    t = asercion("SELECT a FROM ${data()} JOIN `otro.dataset.tabla` USING (a)")
    validar_estatico(t, COLUMNAS)
    assert any("otras tablas" in e for e in t.errores)
    t = asercion("DELETE FROM ${data()} WHERE TRUE")
    validar_estatico(t, COLUMNAS)
    assert any("SELECT" in e for e in t.errores)
