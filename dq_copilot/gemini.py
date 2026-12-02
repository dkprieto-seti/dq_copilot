"""Generación de reglas complejas con Gemini en Vertex AI.

Usa el SDK google-genai en modo Vertex AI, con salida JSON controlada por un
esquema. El modelo solo propone la expresión SQL; la validación y la
construcción del YAML las hace Python.
"""
from __future__ import annotations

import json
import logging
import random
import time
from typing import Any, Protocol

from .modelos import Columna, ReglaFuncional, ReglaTecnica, normalizar_dimension

log = logging.getLogger(__name__)

# Esquema de la respuesta estructurada que se exige al modelo.
ESQUEMA_RESPUESTA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "tipo_expectativa": {
            "type": "STRING",
            "enum": ["ROW_CONDITION", "TABLE_CONDITION", "SQL_ASSERTION", "NO_TRADUCIBLE"],
            "description": (
                "ROW_CONDITION se evalúa fila a fila; TABLE_CONDITION es un agregado sobre toda la tabla; "
                "SQL_ASSERTION es una consulta que devuelve las filas o grupos que INCUMPLEN (agregados por grupo)."
            ),
        },
        "sql_statement": {
            "type": "STRING",
            "description": "Solo para SQL_ASSERTION: SELECT ... FROM ${data()} ... que devuelve lo que INCUMPLE la regla.",
        },
        "sql_expression": {
            "type": "STRING",
            "description": "Expresión booleana GoogleSQL que es TRUE cuando el dato CUMPLE la regla. Sin SELECT, FROM ni punto y coma.",
        },
        "columnas_usadas": {"type": "ARRAY", "items": {"type": "STRING"}},
        "explicacion": {"type": "STRING"},
        "confianza": {"type": "NUMBER", "description": "Entre 0 y 1."},
        "casos_prueba": {
            "type": "OBJECT",
            "properties": {
                "positivos": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Filas de ejemplo que cumplen."},
                "negativos": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Filas de ejemplo que incumplen."},
            },
        },
    },
    "required": ["tipo_expectativa", "sql_expression", "columnas_usadas", "explicacion", "confianza"],
}

INSTRUCCIONES_SISTEMA = """Eres un ingeniero de calidad de datos experto en GoogleSQL (BigQuery) y Dataplex Data Quality.
Traduces reglas de negocio escritas en español a una expresión booleana GoogleSQL.

Reglas obligatorias:
- La expresión devuelve TRUE cuando el registro CUMPLE la regla.
- Usa EXCLUSIVAMENTE las columnas listadas en el contexto, con su nombre exacto.
- Respeta los tipos de datos (usa SAFE_CAST si comparas tipos distintos).
- Las condiciones del tipo "si A entonces B" se escriben como (NOT A) OR B, cuidando los NULL.
- Convenciones del equipo:
  * Reglas de VALIDEZ: los NULL se aceptan (agrega "OR <campo> IS NULL"), salvo que la regla exija obligatoriedad.
  * Obligatoriedad condicional (COMPLETITUD): COALESCE(<condición de excepción>, FALSE) OR NULLIF(TRIM(CAST(<campo> AS STRING)), '') IS NOT NULL.
  * Comparaciones de texto robustas: UPPER(TRIM(<columna>)) contra literales en mayúscula, salvo que la regla indique valores exactos.
- Las observaciones del negocio, si existen, son contexto adicional de la regla.
- En ROW_CONDITION y TABLE_CONDITION no uses SELECT, subconsultas, DDL, DML ni punto y coma
  (IS DISTINCT FROM / IS NOT DISTINCT FROM sí están permitidos).
- TABLE_CONDITION solo si la regla exige un agregado sobre toda la tabla (conteos, sumas totales).
- Si la regla exige agregar por grupo (p. ej. "la suma de porcentajes por póliza debe ser 100"):
  1) si existe una columna precalculada que ya resuelve el agregado (p. ej. *_TOTAL), usa ROW_CONDITION sobre ella;
  2) si no, usa SQL_ASSERTION con sql_statement = SELECT <claves> FROM ${data()} GROUP BY <claves> HAVING <incumplimiento>.
  ${data()} es la única tabla permitida; deja sql_expression vacío.
- Usa los nombres de atributo y los valores conocidos de cada columna para relacionar los términos de negocio
  ("cobertura inicial", "póliza finalizada", "anulada") con la columna y el valor correctos.
- Solo si después de eso la regla sigue siendo ambigua o requiere columnas que no existen, responde NO_TRADUCIBLE.
"""


class ClienteLLM(Protocol):
    def generar(self, prompt: str) -> dict[str, Any]: ...


class ClienteGeminiVertex:
    """Cliente real de Gemini sobre Vertex AI (no requiere GPU ni entrenamiento)."""

    def __init__(self, proyecto: str, region: str, modelo: str, max_reintentos: int = 3):
        from google import genai
        from google.genai import types

        self._types = types
        self._cliente = genai.Client(vertexai=True, project=proyecto, location=region)
        self._modelo = modelo
        self._max_reintentos = max_reintentos

    def generar(self, prompt: str) -> dict[str, Any]:
        config = self._types.GenerateContentConfig(
            system_instruction=INSTRUCCIONES_SISTEMA,
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=ESQUEMA_RESPUESTA,
        )
        ultimo_error: Exception | None = None
        for intento in range(1, self._max_reintentos + 1):
            try:
                resp = self._cliente.models.generate_content(model=self._modelo, contents=prompt, config=config)
                return json.loads(resp.text)
            except Exception as e:  # cuota, red o JSON inválido: reintento con backoff
                ultimo_error = e
                log.warning("Gemini intento %s/%s falló: %s", intento, self._max_reintentos, e)
                time.sleep(2 ** intento + random.uniform(0, 1))  # jitter: evita reintentos sincronizados en paralelo
        raise RuntimeError(f"Gemini no respondió tras {self._max_reintentos} intentos: {ultimo_error}")


def _linea_columna(c: Columna) -> str:
    linea = f"- {c.nombre} ({c.tipo})"
    if c.atributo:
        linea += f": {c.atributo}"
        if c.descripcion:
            linea += f" — {c.descripcion}"
    if c.valores_conocidos:
        linea += f" | valores conocidos: {', '.join(c.valores_conocidos[:30])}"
    return linea


def construir_prompt(regla: ReglaFuncional, columnas: list[Columna], ejemplos: list[dict[str, Any]],
                     alcance: str | None = None) -> str:
    lista_columnas = "\n".join(_linea_columna(c) for c in columnas)
    bloque_ejemplos = "\n".join(
        f"* Regla: {e['descripcion']}\n  Campo: {e.get('campo')}\n"
        + (f"  SQL_ASSERTION: {e['sql_statement']}" if e.get("sql_statement") else f"  SQL: {e.get('sql_expression')}")
        for e in ejemplos
    )
    return f"""Traduce la siguiente regla de calidad.

Dominio: {regla.dominio}
Vista evaluada: {regla.tabla_fqn}
Columnas disponibles en la vista (nombre, tipo, atributo de negocio y valores conocidos):
{lista_columnas}

Ejemplos de reglas ya aprobadas por el equipo:
{bloque_ejemplos or '(sin ejemplos)'}

Regla a traducir:
- Regla: {regla.nom_regla} ({regla.cod_regla})
- Atributo: {regla.atributo}
- Campo objetivo (CAMPO_CONSOLIDACION): {regla.campo or '(no indicado)'}
- Dimensión de calidad: {regla.dimension or '(no indicada)'}
- Descripción funcional: {regla.descripcion}
- Observaciones: {regla.observaciones or '(ninguna)'}
- Tabla de consolidación del atributo: {regla.tabla_consolidacion or '(no indicada)'}
""" + (f"""
Nota: la vista une varias fuentes. El filtro de alcance "{alcance}" se agrega automáticamente
después; NO lo incluyas en la expresión.
""" if alcance else "")


def generar_regla_compleja(
    regla: ReglaFuncional,
    columnas: list[Columna],
    cliente: ClienteLLM,
    ejemplos: list[dict[str, Any]],
    alcance: str | None = None,
) -> ReglaTecnica:
    dimension = normalizar_dimension(regla.dimension) or "VALIDITY"
    tecnica = ReglaTecnica(regla=regla, origen="gemini", expectativa="rowConditionExpectation",
                           dimension=dimension, columna=regla.campo, ignore_null=False)
    try:
        resp = cliente.generar(construir_prompt(regla, columnas, ejemplos, alcance))
    except Exception as e:
        tecnica.errores.append(f"Error invocando Gemini: {e}")
        return tecnica

    tecnica.explicacion = resp.get("explicacion")
    tecnica.confianza = resp.get("confianza")
    tecnica.casos_prueba = resp.get("casos_prueba")
    tipo = resp.get("tipo_expectativa")
    sql = (resp.get("sql_expression") or "").strip()

    if tipo == "NO_TRADUCIBLE":
        tecnica.errores.append(f"Gemini indicó que la regla no es traducible: {tecnica.explicacion}")
    elif tipo == "SQL_ASSERTION":
        sentencia = (resp.get("sql_statement") or "").strip().rstrip(";").strip()
        tecnica.expectativa = "sqlAssertion"
        tecnica.ignore_null = None
        tecnica.parametros_expectativa = {"sqlStatement": sentencia}
        if not sentencia:
            tecnica.errores.append("Gemini devolvió una sentencia SQL vacía")
        _advertir_confianza(tecnica)
        return tecnica
    elif tipo == "TABLE_CONDITION":
        tecnica.expectativa = "tableConditionExpectation"
        tecnica.ignore_null = None
    elif tipo != "ROW_CONDITION":
        tecnica.errores.append(f"tipo_expectativa inesperado: {tipo}")

    if not sql and tipo != "NO_TRADUCIBLE":
        tecnica.errores.append("Gemini devolvió una expresión SQL vacía")
    tecnica.parametros_expectativa = {"sqlExpression": sql}
    _advertir_confianza(tecnica)
    return tecnica


def _advertir_confianza(tecnica: ReglaTecnica) -> None:
    if isinstance(tecnica.confianza, (int, float)) and tecnica.confianza < 0.7 and tecnica.valida:
        tecnica.advertencias.append(f"Confianza baja de Gemini ({tecnica.confianza}): revisar con prioridad")
