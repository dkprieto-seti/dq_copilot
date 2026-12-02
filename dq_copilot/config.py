"""Configuración del copiloto DQ, leída desde variables de entorno.

Los valores por defecto corresponden al ambiente de desarrollo visto en el
proyecto Terraform (asu-data-dev, us-east1) y en los esquemas de BigQuery.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(valor: str | None, defecto: bool) -> bool:
    if valor is None:
        return defecto
    return valor.strip().lower() in {"1", "true", "si", "sí", "yes"}


def _lista(valor: str | None, defecto: str) -> list[str]:
    return [x.strip() for x in (valor if valor is not None else defecto).split(",") if x.strip()]


@dataclass(frozen=True)
class Config:
    proyecto: str = field(default_factory=lambda: os.getenv("GCP_PROJECT", "asu-data-dev"))
    entorno: str = field(default_factory=lambda: os.getenv("ENTORNO", "dev"))
    region_vertex: str = field(default_factory=lambda: os.getenv("VERTEX_LOCATION", "us-east1"))

    # Tablas de gobierno alimentadas desde el Excel "Dominios de Datos y Reglas de Calidad".
    dataset_metadatos: str = field(
        default_factory=lambda: os.getenv("BQ_DATASET_METADATOS", "gcp_ds_asu_dominio_datos_dev")
    )
    tabla_dominios: str = field(default_factory=lambda: os.getenv("BQ_TABLA_DOMINIOS", "TBL_DOMINIO_DATOS"))
    tabla_atributos: str = field(default_factory=lambda: os.getenv("BQ_TABLA_ATRIBUTOS", "TBL_ATRIBUTOS_DOMINIO"))
    tabla_reglas: str = field(default_factory=lambda: os.getenv("BQ_TABLA_REGLAS", "TBL_REGLAS_CALIDAD"))

    # Vista base de cada dominio (la que evalúa Dataplex). Mismo patrón que terraform.tfvars:
    #   gcp_ds_asu_zona_consumo_interno_dominio_<dominio>_<entorno>.VW_<DOMINIO>
    patron_dataset_vista: str = field(
        default_factory=lambda: os.getenv(
            "PATRON_DATASET_VISTA", "gcp_ds_asu_zona_consumo_interno_dominio_{dominio}_{entorno}"
        )
    )
    patron_tabla_vista: str = field(default_factory=lambda: os.getenv("PATRON_TABLA_VISTA", "VW_{DOMINIO}"))

    # ESTADO_REGLA que NO se generan. En el Excel, las reglas en 0 no aparecen en los YAML actuales.
    estados_regla_excluidos: list[str] = field(
        default_factory=lambda: _lista(os.getenv("ESTADOS_REGLA_EXCLUIDOS"), "0")
    )

    # Encabezado del YAML (mismo que usan los archivos actuales).
    sampling_percent: int = field(default_factory=lambda: int(os.getenv("SAMPLING_PERCENT", "100")))

    modelo_gemini: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    max_reintentos_gemini: int = field(default_factory=lambda: int(os.getenv("GEMINI_MAX_REINTENTOS", "3")))
    # Llamadas simultáneas a Gemini y a BigQuery (dry run / listas). 1 = secuencial.
    concurrencia_gemini: int = field(default_factory=lambda: int(os.getenv("GEMINI_CONCURRENCIA", "8")))
    concurrencia_bigquery: int = field(default_factory=lambda: int(os.getenv("BQ_CONCURRENCIA", "8")))

    ruta_catalogo: str = field(
        default_factory=lambda: os.getenv(
            "CATALOGO_PLANTILLAS",
            os.path.join(os.path.dirname(os.path.dirname(__file__)), "catalogo", "catalogo_base.yaml"),
        )
    )

    bucket_salida: str = field(default_factory=lambda: os.getenv("GCS_BUCKET_SALIDA", "gcp-bck-asu-calidad-datos-dev"))
    prefijo_salida: str = field(default_factory=lambda: os.getenv("GCS_PREFIJO_SALIDA", "dq_copilot"))

    # Ajustar mayúsculas/tildes de las listas de referencia con los valores reales de la vista.
    conciliar_listas: bool = field(default_factory=lambda: _bool(os.getenv("CONCILIAR_LISTAS"), True))

    validar_dry_run: bool = field(default_factory=lambda: _bool(os.getenv("VALIDAR_DRY_RUN"), True))
    umbral_defecto: float = field(default_factory=lambda: float(os.getenv("UMBRAL_DEFECTO", "1.0")))

    def fqn(self, tabla: str) -> str:
        return f"{self.proyecto}.{self.dataset_metadatos}.{tabla}"

    def vista_dominio(self, slug: str) -> tuple[str, str]:
        """(dataset, tabla) de la vista base del dominio."""
        valores = {"dominio": slug, "DOMINIO": slug.upper(), "entorno": self.entorno}
        return self.patron_dataset_vista.format(**valores), self.patron_tabla_vista.format(**valores)
