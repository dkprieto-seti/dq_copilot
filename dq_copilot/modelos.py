"""Estructuras de datos del copiloto DQ."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

# Dimensiones del Excel -> dimensiones aceptadas por Dataplex.
MAPA_DIMENSIONES = {
    "COMPLETITUD": "COMPLETENESS",
    "VALIDEZ": "VALIDITY",
    "CONSISTENCIA": "CONSISTENCY",
    "UNICIDAD": "UNIQUENESS",
    "EXACTITUD": "ACCURACY",
    "OPORTUNIDAD": "FRESHNESS",
    "COMPLETENESS": "COMPLETENESS",
    "VALIDITY": "VALIDITY",
    "CONSISTENCY": "CONSISTENCY",
    "UNIQUENESS": "UNIQUENESS",
    "ACCURACY": "ACCURACY",
    "FRESHNESS": "FRESHNESS",
    "VOLUME": "VOLUME",
}


def sin_tildes(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def normalizar_dimension(dimension: str | None) -> str | None:
    if not dimension:
        return None
    return MAPA_DIMENSIONES.get(sin_tildes(str(dimension)).strip().upper())


def slug_dominio(nombre: str) -> str:
    """'Pólizas' -> 'polizas', 'Seguro Previsional' -> 'seguro_previsional' (carpetas de Terraform)."""
    return re.sub(r"[^a-z0-9]+", "_", sin_tildes(nombre).lower()).strip("_")


@dataclass
class Dominio:
    codigo: int
    nombre: str
    estado: str | None = None

    @property
    def slug(self) -> str:
        return slug_dominio(self.nombre)


@dataclass
class ReglaFuncional:
    """Una fila de TBL_REGLAS_CALIDAD cruzada con TBL_ATRIBUTOS_DOMINIO."""

    cod_dominio: int
    dominio: str
    cod_atributo: int
    atributo: str
    cod_regla: str  # R1, R2... (se repite entre atributos)
    nom_regla: str  # no-nulo, lista-referencia, va-dato-numerico... => name del YAML
    dimension: str | None
    descripcion: str
    campo: str | None  # CAMPO_CONSOLIDACION => column del YAML
    tabla_consolidacion: str | None = None
    umbral: float | None = None  # en el Excel viene en porcentaje (100, 98, 95)
    estado: str | None = None
    criticidad: str | None = None
    observaciones: str | None = None
    des_atributo: str | None = None
    # Vista base del dominio donde se evalúa la regla.
    proyecto: str = ""
    dataset: str = ""
    tabla: str = ""

    @property
    def id_regla(self) -> str:
        return f"{self.cod_atributo}-{self.cod_regla}"

    @property
    def tabla_fqn(self) -> str:
        return f"{self.proyecto}.{self.dataset}.{self.tabla}"

    @property
    def threshold(self) -> float | None:
        if self.umbral is None:
            return None
        valor = float(self.umbral)
        return round(valor / 100, 4) if valor > 1 else valor


@dataclass
class Columna:
    nombre: str
    tipo: str
    # Contexto de negocio para Gemini (se completa con TBL_ATRIBUTOS_DOMINIO y las listas del dominio).
    atributo: str | None = None
    descripcion: str | None = None
    valores_conocidos: list[str] = field(default_factory=list)


@dataclass
class ReglaTecnica:
    """Resultado de traducir una regla funcional a una regla Dataplex."""

    regla: ReglaFuncional
    origen: str  # "catalogo" | "gemini"
    expectativa: str  # non_null_expectation, set_expectation, rowConditionExpectation...
    parametros_expectativa: dict[str, Any] = field(default_factory=dict)
    dimension: str = "VALIDITY"
    columna: str | None = None
    ignore_null: bool | None = None
    plantilla: str | None = None
    explicacion: str | None = None
    confianza: float | None = None
    casos_prueba: dict[str, Any] | None = None
    errores: list[str] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)

    @property
    def valida(self) -> bool:
        return not self.errores
