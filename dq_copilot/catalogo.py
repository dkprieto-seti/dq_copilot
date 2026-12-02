"""Resolución determinística de reglas estándar con el catálogo base de plantillas."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from .modelos import ReglaFuncional, ReglaTecnica, normalizar_dimension, sin_tildes

_MARCADOR = re.compile(r"\{([a-z_]+)\}")
DIMENSION_POR_EXPECTATIVA = {
    "non_null_expectation": "COMPLETENESS",
    "uniqueness_expectation": "UNIQUENESS",
}


@dataclass
class Plantilla:
    codigo: str
    expectativa: str
    ignore_null: bool | None = None
    nombres_regla: list[str] = field(default_factory=list)
    prefijos_regla: list[str] = field(default_factory=list)
    patrones: list[re.Pattern] = field(default_factory=list)
    sql: str | None = None
    extractor: str | None = None


# ---------------------------------------------------------------- extractores
def extraer_lista(descripcion: str) -> list[str] | None:
    """Valores de una lista de referencia escrita en la descripción.

    'Valida los valores de la lista de referencia (CC , TI, RCN)' -> ['CC', 'TI', 'RCN']
    'Validar con lista de referencia: Vigente, Aceptada, Cancelada' -> ['Vigente', 'Aceptada', 'Cancelada']
    'Los valores que puede tomar son: Si o No' -> ['Si', 'No']
    """
    texto = descripcion or ""
    minimo = 2
    con_coma = [x for x in re.findall(r"\(([^()]+)\)", texto) if "," in x]
    if ":" in texto:
        bruto = texto.split(":", 1)[1]
        minimo = 1  # "Valores posibles: Protección S.A." es una lista de un valor
    elif con_coma:
        bruto = max(con_coma, key=len)
    else:
        return None
    partes = re.split(r"\s*(?:,|;|\n|\s+y\s+|\s+o\s+)\s*", bruto.strip())
    valores = [p.strip().strip("'\"").strip() for p in partes if p and p.strip()]
    if len(valores) < minimo or len(valores) > 60 or any(len(v) > 100 for v in valores):
        return None
    vistos: list[str] = []
    for v in valores:
        if v not in vistos:
            vistos.append(v)
    return vistos


def extraer_longitud(descripcion: str) -> dict[str, int] | None:
    texto = (descripcion or "").lower()
    exacta = re.search(r"debe (?:ser|tener) (?:de )?(\d+) (?:d[ií]gitos|caracteres)", texto)
    if exacta:
        n = int(exacta.group(1))
        return {"minimo": n, "maximo": n}
    prm: dict[str, int] = {}
    if m := re.search(r"m[ií]nim[ao]\D{0,25}?(\d+)", texto):
        prm["minimo"] = int(m.group(1))
    if m := re.search(r"m[aá]xim[ao]\D{0,25}?(\d+)", texto):
        prm["maximo"] = int(m.group(1))
    elif m := re.search(r"m[aá]s de (\d+)", texto):
        prm["maximo"] = int(m.group(1))
    return prm or None


def sql_longitud(campo: str, prm: dict[str, int]) -> str:
    largo = f"LENGTH(CAST({campo} AS STRING))"
    condiciones = []
    if "minimo" in prm:
        condiciones.append(f"{largo} >= {prm['minimo']}")
    if "maximo" in prm:
        condiciones.append(f"{largo} <= {prm['maximo']}")
    return f"({' AND '.join(condiciones)}) OR {campo} IS NULL"


# ------------------------------------------------------------------ catálogo
class CatalogoPlantillas:
    def __init__(self, contenido: dict[str, Any]):
        self.plantillas: list[Plantilla] = []
        for codigo, p in (contenido.get("plantillas") or {}).items():
            self.plantillas.append(
                Plantilla(
                    codigo=codigo.upper(),
                    expectativa=p["expectativa"],
                    ignore_null=p.get("ignore_null"),
                    nombres_regla=[n.lower() for n in (p.get("nombres_regla") or [])],
                    prefijos_regla=[n.lower() for n in (p.get("prefijos_regla") or [])],
                    patrones=[re.compile(x, re.IGNORECASE) for x in (p.get("patrones") or [])],
                    sql=p.get("sql"),
                    extractor=p.get("extractor"),
                )
            )
        self.marcadores_complejidad = [
            re.compile(x, re.IGNORECASE) for x in (contenido.get("marcadores_complejidad") or [])
        ]
        self.ejemplos_gemini: list[dict[str, Any]] = list(contenido.get("ejemplos_gemini") or [])
        self.alcances: dict[str, str] = {
            k.upper(): v for k, v in (contenido.get("alcance_por_tabla_consolidacion") or {}).items()
        }

    def alcance(self, regla: ReglaFuncional) -> str | None:
        return self.alcances.get((regla.tabla_consolidacion or "").strip().upper())

    @classmethod
    def desde_texto(cls, texto: str) -> "CatalogoPlantillas":
        return cls(yaml.safe_load(texto) or {})

    @classmethod
    def cargar(cls, ruta: str) -> "CatalogoPlantillas":
        """Carga el catálogo desde una ruta local o gs://bucket/objeto."""
        if ruta.startswith("gs://"):
            from google.cloud import storage

            bucket, _, objeto = ruta[5:].partition("/")
            texto = storage.Client().bucket(bucket).blob(objeto).download_as_text()
        else:
            with open(ruta, encoding="utf-8") as f:
                texto = f.read()
        return cls.desde_texto(texto)

    def es_compleja(self, descripcion: str | None) -> bool:
        return any(m.search(descripcion or "") for m in self.marcadores_complejidad)

    def identificar(self, regla: ReglaFuncional) -> Plantilla | None:
        """Plantilla aplicable o None si la regla debe ir a Gemini.

        1. Reglas condicionales o multi-campo (marcadores de complejidad) -> Gemini.
        2. NOM_REGLA conocido (no-nulo, lista-referencia, va-lista-*, va-dato-numerico...).
        3. Patrones sobre DES_REGLA (para NOM_REGLA propios como va-genero).
        """
        if not regla.campo or self.es_compleja(regla.descripcion):
            return None
        nombre = (regla.nom_regla or "").strip().lower()
        for p in self.plantillas:
            if nombre in p.nombres_regla or any(nombre.startswith(x) for x in p.prefijos_regla):
                return p
        for p in self.plantillas:
            if any(x.search(regla.descripcion or "") for x in p.patrones):
                return p
        return None

    def resolver(self, regla: ReglaFuncional, plantilla: Plantilla) -> ReglaTecnica | None:
        """Regla técnica, o None si no se pudieron extraer los parámetros (se envía a Gemini)."""
        dimension = (
            normalizar_dimension(regla.dimension)
            or DIMENSION_POR_EXPECTATIVA.get(plantilla.expectativa)
            or "VALIDITY"
        )
        tecnica = ReglaTecnica(
            regla=regla,
            origen="catalogo",
            expectativa=plantilla.expectativa,
            dimension=dimension,
            columna=regla.campo,
            ignore_null=plantilla.ignore_null,
            plantilla=plantilla.codigo,
        )
        campo = regla.campo
        if plantilla.extractor == "lista":
            valores = extraer_lista(regla.descripcion)
            if not valores:
                return None
            tecnica.parametros_expectativa = {"values": valores}
            tecnica.advertencias.append(
                "Valores tomados de la descripción: confirmar mayúsculas y tildes contra los datos reales"
            )
        elif plantilla.extractor == "longitud":
            prm = extraer_longitud(regla.descripcion)
            if not prm:
                return None
            tecnica.parametros_expectativa = {"sqlExpression": sql_longitud(campo, prm)}
        elif plantilla.sql:
            tecnica.parametros_expectativa = {
                "sqlExpression": _MARCADOR.sub(lambda m: campo if m.group(1) == "campo" else m.group(0), plantilla.sql)
            }
        else:
            tecnica.parametros_expectativa = {}
        return tecnica


# ------------------------------------------------------------ post-proceso
def _literal(valor: str) -> str:
    return "'" + str(valor).replace("\\", "\\\\").replace("'", "\\'") + "'"


def aplicar_alcance(tecnica: ReglaTecnica, alcance: str) -> None:
    """Limita la regla a las filas de su tabla de consolidación (convierte a rowCondition)."""
    c = tecnica.columna
    exp = tecnica.expectativa
    if exp == "non_null_expectation":
        expr = f"{c} IS NOT NULL"
    elif exp == "set_expectation":
        valores = ", ".join(_literal(v) for v in tecnica.parametros_expectativa.get("values", []))
        expr = f"{c} IS NULL OR {c} IN ({valores})"
    elif exp == "rowConditionExpectation":
        expr = tecnica.parametros_expectativa["sqlExpression"].strip()
    else:
        tecnica.advertencias.append(f"No se pudo aplicar el alcance '{alcance}' a {exp}; revisar manualmente")
        return
    tecnica.expectativa = "rowConditionExpectation"
    tecnica.ignore_null = False
    tecnica.parametros_expectativa = {"sqlExpression": f"NOT COALESCE({alcance}, FALSE) OR ({expr})"}


def _clave(valor: str) -> str:
    return sin_tildes(str(valor)).strip().lower()


def conciliar_valores(tecnica: ReglaTecnica, valores_reales: list[str]) -> None:
    """Ajusta mayúsculas/tildes de la lista extraída a los valores reales de la vista.

    'fallecimiento, inválidez' en el Excel -> 'Fallecimiento', 'Invalidez' si así están en los datos.
    """
    if tecnica.expectativa != "set_expectation" or not valores_reales:
        return
    reales = {}
    for v in valores_reales:
        if v is not None:
            reales.setdefault(_clave(v), str(v))
    ajustados, cambios, ausentes = [], [], []
    for v in tecnica.parametros_expectativa.get("values", []):
        real = reales.get(_clave(v))
        if real is None:
            ausentes.append(v)
            ajustados.append(v)
        else:
            if real != v:
                cambios.append(f"{v} -> {real}")
            ajustados.append(real)
    tecnica.parametros_expectativa = {"values": ajustados}
    tecnica.advertencias = [a for a in tecnica.advertencias if not a.startswith("Valores tomados")]
    if cambios:
        tecnica.advertencias.append(f"Valores ajustados a como están en los datos: {', '.join(cambios)}")
    if ausentes:
        tecnica.advertencias.append(f"Valores de la lista que no aparecen en los datos: {', '.join(ausentes)}")
