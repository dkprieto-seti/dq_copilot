"""Acceso a BigQuery: dominios, reglas con su CAMPO_CONSOLIDACION, columnas de la vista y dry run."""
from __future__ import annotations

import logging

from .config import Config
from .modelos import Columna, Dominio, ReglaFuncional, slug_dominio

log = logging.getLogger(__name__)


def _entero(valor) -> int | None:
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


class RepositorioBigQuery:
    def __init__(self, config: Config, cliente=None):
        from google.cloud import bigquery

        self._bq = bigquery
        self.config = config
        self.cliente = cliente or bigquery.Client(project=config.proyecto)

    # ------------------------------------------------------------ dominios
    def listar_dominios(self) -> list[Dominio]:
        # QUALIFY: si la carga del Excel se hace por append, se toma la versión más reciente.
        sql = f"""
            SELECT COD_DOMINIO, NOM_DOMINIO, DES_ESTADO_DOMINIO
            FROM `{self.config.fqn(self.config.tabla_dominios)}`
            WHERE COD_DOMINIO IS NOT NULL
            QUALIFY ROW_NUMBER() OVER (
              PARTITION BY SAFE_CAST(COD_DOMINIO AS INT64) ORDER BY DAT_INSERTA DESC) = 1
            ORDER BY COD_DOMINIO
        """
        return [
            Dominio(codigo=int(f["COD_DOMINIO"]), nombre=f["NOM_DOMINIO"], estado=f["DES_ESTADO_DOMINIO"])
            for f in self.cliente.query(sql).result()
        ]

    def resolver_dominio(self, valor: str | int) -> Dominio | None:
        """Acepta el código (2), el nombre ('Pólizas') o la carpeta de Terraform ('polizas')."""
        dominios = self.listar_dominios()
        codigo = _entero(valor)
        for d in dominios:
            if codigo is not None and d.codigo == codigo:
                return d
            if slug_dominio(str(valor)) == d.slug:
                return d
        return None

    # -------------------------------------------------------------- reglas
    def leer_reglas(self, dominio: Dominio) -> list[ReglaFuncional]:
        c = self.config
        dataset_vista, tabla_vista = c.vista_dominio(dominio.slug)
        sql = f"""
            -- En TBL_REGLAS_CALIDAD los códigos y el estado vienen como FLOAT64: se normalizan
            -- a INT64 una sola vez, porque BigQuery no permite PARTITION BY sobre FLOAT64.
            WITH reglas_base AS (
              SELECT
                SAFE_CAST(COD_DOMINIO AS INT64)   AS COD_DOMINIO,
                NOM_DOMINIO,
                SAFE_CAST(COD_ATRIBUTO AS INT64)  AS COD_ATRIBUTO,
                NOM_ATRIBUTO, COD_REGLA, NOM_REGLA, DIMENSION, DES_REGLA, UMBRAL,
                SAFE_CAST(ESTADO_REGLA AS INT64)  AS ESTADO_REGLA,
                OBSERVACIONES, DAT_INSERTA
              FROM `{c.fqn(c.tabla_reglas)}`
            ),
            reglas AS (
              SELECT *
              FROM reglas_base
              WHERE COD_DOMINIO = @cod_dominio
              QUALIFY ROW_NUMBER() OVER (
                PARTITION BY COD_DOMINIO, COD_ATRIBUTO, COD_REGLA, NOM_REGLA ORDER BY DAT_INSERTA DESC) = 1
            ),
            atributos AS (
              SELECT
                SAFE_CAST(COD_DOMINIO AS INT64)   AS COD_DOMINIO,
                SAFE_CAST(COD_ATRIBUTO AS INT64)  AS COD_ATRIBUTO,
                NOM_ATRIBUTO, DES_ATRIBUTO, CRITICIDAD, TABLA_CONSOLIDACION, CAMPO_CONSOLIDACION, ORDEN
              FROM `{c.fqn(c.tabla_atributos)}`
              WHERE SAFE_CAST(COD_DOMINIO AS INT64) = @cod_dominio
              QUALIFY ROW_NUMBER() OVER (
                PARTITION BY SAFE_CAST(COD_DOMINIO AS INT64), SAFE_CAST(COD_ATRIBUTO AS INT64)
                ORDER BY DAT_INSERTA DESC) = 1
            )
            SELECT
              r.COD_DOMINIO, r.NOM_DOMINIO, r.COD_ATRIBUTO,
              COALESCE(a.NOM_ATRIBUTO, r.NOM_ATRIBUTO) AS NOM_ATRIBUTO,
              r.COD_REGLA, r.NOM_REGLA, r.DIMENSION, r.DES_REGLA, r.UMBRAL, r.ESTADO_REGLA,
              r.OBSERVACIONES,
              a.DES_ATRIBUTO, a.CRITICIDAD, a.TABLA_CONSOLIDACION, a.CAMPO_CONSOLIDACION
            FROM reglas r
            LEFT JOIN atributos a
              ON a.COD_ATRIBUTO = r.COD_ATRIBUTO
            WHERE r.ESTADO_REGLA IS NULL
               OR CAST(r.ESTADO_REGLA AS STRING) NOT IN UNNEST(@estados_excluidos)
            ORDER BY a.ORDEN, r.COD_ATRIBUTO, r.COD_REGLA
        """
        job = self.cliente.query(
            sql,
            job_config=self._bq.QueryJobConfig(
                query_parameters=[
                    self._bq.ScalarQueryParameter("cod_dominio", "INT64", dominio.codigo),
                    self._bq.ArrayQueryParameter("estados_excluidos", "STRING", c.estados_regla_excluidos),
                ]
            ),
        )
        return [
            ReglaFuncional(
                cod_dominio=f["COD_DOMINIO"],
                dominio=dominio.nombre,
                cod_atributo=f["COD_ATRIBUTO"],
                atributo=f["NOM_ATRIBUTO"],
                cod_regla=f["COD_REGLA"],
                nom_regla=f["NOM_REGLA"],
                dimension=f["DIMENSION"],
                descripcion=f["DES_REGLA"] or "",
                campo=(f["CAMPO_CONSOLIDACION"] or "").strip() or None,
                tabla_consolidacion=f["TABLA_CONSOLIDACION"],
                umbral=f["UMBRAL"],
                estado=None if f["ESTADO_REGLA"] is None else str(f["ESTADO_REGLA"]),
                criticidad=f["CRITICIDAD"],
                observaciones=f["OBSERVACIONES"],
                des_atributo=f.get("DES_ATRIBUTO"),
                proyecto=c.proyecto,
                dataset=dataset_vista,
                tabla=tabla_vista,
            )
            for f in job.result()
        ]

    # ----------------------------------------------------- vista del dominio
    def columnas_tabla(self, proyecto: str, dataset: str, tabla: str) -> list[Columna]:
        sql = f"""
            SELECT column_name, data_type
            FROM `{proyecto}.{dataset}.INFORMATION_SCHEMA.COLUMNS`
            WHERE table_name = @tabla
            ORDER BY ordinal_position
        """
        try:
            job = self.cliente.query(
                sql,
                job_config=self._bq.QueryJobConfig(
                    query_parameters=[self._bq.ScalarQueryParameter("tabla", "STRING", tabla)]
                ),
            )
            return [Columna(nombre=f["column_name"], tipo=f["data_type"]) for f in job.result()]
        except Exception as e:  # dataset inexistente (dominio sin vista todavía)
            log.warning("No se pudieron leer columnas de %s.%s.%s: %s", proyecto, dataset, tabla, e)
            return []

    def valores_distintos(self, proyecto: str, dataset: str, tabla: str, columna: str, limite: int = 500) -> list[str]:
        sql = f"""
            SELECT DISTINCT CAST(`{columna}` AS STRING) AS valor
            FROM `{proyecto}.{dataset}.{tabla}`
            WHERE `{columna}` IS NOT NULL
            LIMIT {int(limite)}
        """
        try:
            return [f["valor"] for f in self.cliente.query(sql).result()]
        except Exception as e:
            log.warning("No se pudieron leer valores de %s: %s", columna, e)
            return []

    def dry_run(self, sql: str) -> None:
        self.cliente.query(sql, job_config=self._bq.QueryJobConfig(dry_run=True, use_query_cache=False))
