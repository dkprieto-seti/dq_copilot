"""Validación técnica de las reglas antes de generar el YAML.

Dos niveles:
1. Validación estática (sin costo): palabras prohibidas, columnas inexistentes,
   campo objetivo, dimensión.
2. Dry run en BigQuery (opcional, sin costo de bytes): confirma sintaxis y tipos
   contra la tabla real.
"""
from __future__ import annotations

import re
from typing import Protocol

from .modelos import Columna, ReglaTecnica

DIMENSIONES_DATAPLEX = {"COMPLETENESS", "VALIDITY", "CONSISTENCY", "UNIQUENESS", "ACCURACY", "FRESHNESS", "VOLUME"}

PALABRAS_PROHIBIDAS = {
    "SELECT", "FROM", "INSERT", "UPDATE", "DELETE", "MERGE", "DROP", "CREATE", "ALTER",
    "TRUNCATE", "GRANT", "REVOKE", "EXECUTE", "CALL", "DECLARE", "BEGIN", "EXPORT", "LOAD",
}

# Palabras clave, literales y tipos GoogleSQL que pueden aparecer sin paréntesis.
PALABRAS_SQL = {
    "AND", "OR", "NOT", "IS", "NULL", "IN", "BETWEEN", "LIKE", "TRUE", "FALSE", "CASE", "WHEN",
    "THEN", "ELSE", "END", "AS", "DISTINCT", "ESCAPE", "IF", "UNNEST", "ALL", "ANY", "SOME",
    "INTERVAL", "DAY", "WEEK", "MONTH", "QUARTER", "YEAR", "HOUR", "MINUTE", "SECOND",
    "MILLISECOND", "MICROSECOND", "DAYOFWEEK", "DAYOFYEAR", "ISOWEEK", "ISOYEAR",
    "CURRENT_DATE", "CURRENT_DATETIME", "CURRENT_TIMESTAMP", "CURRENT_TIME",
    "STRING", "BYTES", "INT64", "INTEGER", "INT", "SMALLINT", "BIGINT", "TINYINT", "BYTEINT",
    "NUMERIC", "DECIMAL", "BIGNUMERIC", "BIGDECIMAL", "FLOAT64", "BOOL", "BOOLEAN",
    "DATE", "DATETIME", "TIME", "TIMESTAMP", "JSON", "ARRAY", "STRUCT", "RANGE",
    "OVER", "PARTITION", "BY", "ORDER", "ASC", "DESC", "ROWS", "UNBOUNDED", "PRECEDING",
    "FOLLOWING", "CURRENT", "ROW", "IGNORE", "RESPECT", "NULLS", "AT", "TIME_ZONE", "SAFE",
}

_LITERAL = re.compile(r"(?:\b[rRbB]{1,2})?(?:'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")
_IDENTIFICADOR = re.compile(r"`([^`]+)`|\b([A-Za-z_][A-Za-z0-9_]*)\b(\s*\()?")
_NUMERO_CON_EXPONENTE = re.compile(r"\b\d+(\.\d+)?[eE][+-]?\d+\b")


# GoogleSQL válido que contiene la palabra FROM: no es una consulta.
_DISTINCT_FROM = re.compile(r"\bIS\s+(NOT\s+)?DISTINCT\s+FROM\b", re.IGNORECASE)
_EXTRACT_FROM = re.compile(r"(\bEXTRACT\s*\(\s*\w+(?:\s*\(\s*\w+\s*\))?\s+)FROM\b", re.IGNORECASE)
_DATA = "${data()}"


def _neutralizar(sql: str) -> str:
    """Quita los FROM que son parte de expresiones válidas (IS DISTINCT FROM, EXTRACT(... FROM ...))."""
    return _EXTRACT_FROM.sub(r"\1, ", _DISTINCT_FROM.sub(" = ", sql))
_TABLA_EXTERNA = re.compile(r"\b(FROM|JOIN)\s+(?!\$\{data\(\)\})", re.IGNORECASE)


class EjecutorDryRun(Protocol):
    def dry_run(self, sql: str) -> None:
        """Lanza excepción si la consulta no es válida."""


def identificadores_no_reconocidos(sql: str, columnas: list[Columna]) -> list[str]:
    nombres = {c.nombre.upper() for c in columnas}
    sin_literales = _NUMERO_CON_EXPONENTE.sub(" ", _LITERAL.sub(" '' ", _neutralizar(sql)))
    desconocidos: list[str] = []
    for m in _IDENTIFICADOR.finditer(sin_literales):
        nombre = m.group(1) or m.group(2)
        es_funcion = bool(m.group(3))
        if es_funcion:
            continue
        clave = nombre.upper()
        if clave in nombres or clave in PALABRAS_SQL:
            continue
        if nombre not in desconocidos:
            desconocidos.append(nombre)
    return desconocidos


def validar_estatico(tecnica: ReglaTecnica, columnas: list[Columna]) -> None:
    """Agrega errores en tecnica.errores. No lanza excepciones."""
    nombres = {c.nombre.upper() for c in columnas}

    if tecnica.dimension not in DIMENSIONES_DATAPLEX:
        tecnica.errores.append(f"Dimensión no válida para Dataplex: {tecnica.dimension}")

    if tecnica.columna and tecnica.columna.upper() not in nombres:
        tecnica.errores.append(f"El campo objetivo '{tecnica.columna}' no existe en {tecnica.regla.tabla_fqn}")

    if tecnica.expectativa == "sqlAssertion":
        _validar_asercion(tecnica)
        return
    sql = tecnica.parametros_expectativa.get("sqlExpression")
    if sql is None:
        return
    sin_literales = _neutralizar(_LITERAL.sub("''", sql))
    if ";" in sin_literales or "--" in sin_literales or "/*" in sin_literales:
        tecnica.errores.append("La expresión contiene ';' o comentarios SQL")
    tokens = {t.upper() for t in re.findall(r"[A-Za-z_]+", sin_literales)}
    prohibidas = sorted(tokens & PALABRAS_PROHIBIDAS)
    if prohibidas:
        tecnica.errores.append(f"La expresión contiene palabras no permitidas: {prohibidas}")
    desconocidos = identificadores_no_reconocidos(sql, columnas)
    if desconocidos:
        tecnica.errores.append(f"Columnas inexistentes en la tabla: {desconocidos}")


def _validar_asercion(tecnica: ReglaTecnica) -> None:
    """sqlAssertion: SELECT que devuelve lo que incumple, solo sobre ${data()} (la vista del dominio)."""
    sql = tecnica.parametros_expectativa.get("sqlStatement") or ""
    sin_literales = _LITERAL.sub("''", sql)
    if not re.match(r"\s*(SELECT|WITH)\b", sin_literales, re.IGNORECASE):
        tecnica.errores.append("La aserción debe ser una consulta SELECT")
    if _DATA not in sin_literales:
        tecnica.errores.append("La aserción debe leer de ${data()}")
    if _TABLA_EXTERNA.search(_neutralizar(sin_literales)):
        tecnica.errores.append("La aserción solo puede leer de ${data()}, no de otras tablas")
    if ";" in sin_literales or "--" in sin_literales or "/*" in sin_literales:
        tecnica.errores.append("La aserción contiene ';' o comentarios SQL")
    tokens = {t.upper() for t in re.findall(r"[A-Za-z_]+", sin_literales)}
    prohibidas = sorted(tokens & (PALABRAS_PROHIBIDAS - {"SELECT", "FROM"}))
    if prohibidas:
        tecnica.errores.append(f"La aserción contiene palabras no permitidas: {prohibidas}")


def validar_dry_run(tecnica: ReglaTecnica, ejecutor: EjecutorDryRun) -> None:
    if tecnica.errores:
        return
    tabla = f"`{tecnica.regla.tabla_fqn}`"
    if tecnica.expectativa == "sqlAssertion":
        sentencia = tecnica.parametros_expectativa.get("sqlStatement", "").replace(_DATA, tabla)
        try:
            ejecutor.dry_run(f"SELECT COUNT(*) AS incumplimientos FROM ({sentencia})")
        except Exception as e:
            tecnica.errores.append(f"Dry run de BigQuery falló: {e}")
        return
    sql = tecnica.parametros_expectativa.get("sqlExpression")
    if not sql:
        return
    if tecnica.expectativa == "tableConditionExpectation":
        consulta = f"SELECT ({sql}) AS cumple FROM {tabla}"
    else:
        consulta = f"SELECT COUNTIF(NOT ({sql})) AS incumplimientos FROM {tabla}"
    try:
        ejecutor.dry_run(consulta)
    except Exception as e:
        tecnica.errores.append(f"Dry run de BigQuery falló: {e}")
