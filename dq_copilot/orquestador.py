"""Orquestación del copiloto DQ para UN dominio por ejecución.

Flujo:
    dominio (código o nombre) -> TBL_DOMINIO_DATOS
      -> reglas activas de TBL_REGLAS_CALIDAD + CAMPO_CONSOLIDACION de TBL_ATRIBUTOS_DOMINIO
      -> columnas de la vista base VW_<DOMINIO>
      -> por regla: catálogo base (estándar) o Gemini (compleja)
      -> validación estática + dry run contra la vista
      -> rules/<dominio>/<dominio>.yaml (formato Terraform) + reporte.json en Cloud Storage
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from .almacenamiento import Almacenamiento
from .catalogo import CatalogoPlantillas, aplicar_alcance, conciliar_valores
from .config import Config
from .gemini import ClienteLLM, generar_regla_compleja
from .generador_yaml import construir_spec, nombre_regla, serializar_yaml
from .modelos import Columna, ReglaFuncional, ReglaTecnica
from .validador import validar_dry_run, validar_estatico

log = logging.getLogger(__name__)


class DominioNoEncontrado(Exception):
    def __init__(self, dominio: str, disponibles: list[str], motivo: str = "no existe"):
        self.dominio = dominio
        self.disponibles = disponibles
        super().__init__(f"Dominio '{dominio}' {motivo}. Disponibles: {', '.join(disponibles)}")


# Alias para compatibilidad con la versión anterior.
DominioSinReglas = DominioNoEncontrado


@dataclass
class ParametrosEjecucion:
    dominio: str  # código ("2"), nombre ("Pólizas") o carpeta de Terraform ("polizas")
    usar_ia: bool = True  # False = solo catálogo; las complejas quedan reportadas como pendientes
    validar_dry_run: bool | None = None  # None = usar la configuración


class CopilotoDQ:
    def __init__(
        self,
        config: Config,
        repositorio,  # RepositorioBigQuery o un doble de prueba
        catalogo: CatalogoPlantillas,
        almacenamiento: Almacenamiento,
        fabrica_llm: Callable[[], ClienteLLM] | None = None,
    ):
        self.config = config
        self.repo = repositorio
        self.catalogo = catalogo
        self.almacenamiento = almacenamiento
        self._fabrica_llm = fabrica_llm
        self._llm: ClienteLLM | None = None
        self._lock_llm = threading.Lock()

    def _cliente_llm(self) -> ClienteLLM:
        # Se crea solo si hay al menos una regla compleja; el lock evita crearlo dos veces en paralelo.
        with self._lock_llm:
            if self._llm is None:
                if self._fabrica_llm is None:
                    raise RuntimeError("No hay cliente de Gemini configurado")
                self._llm = self._fabrica_llm()
            return self._llm

    # ------------------------------------------------------------------ API
    def ejecutar(self, p: ParametrosEjecucion) -> dict[str, Any]:
        inicio = time.monotonic()
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        hacer_dry_run = self.config.validar_dry_run if p.validar_dry_run is None else p.validar_dry_run

        dominio = self.repo.resolver_dominio(str(p.dominio).strip())
        if dominio is None:
            raise DominioNoEncontrado(str(p.dominio), [d.nombre for d in self.repo.listar_dominios()])
        reglas = self.repo.leer_reglas(dominio)
        if not reglas:
            raise DominioNoEncontrado(dominio.nombre, [d.nombre for d in self.repo.listar_dominios()],
                                      "no tiene reglas activas")

        dataset, vista = self.config.vista_dominio(dominio.slug)
        vista_fqn = f"{self.config.proyecto}.{dataset}.{vista}"
        columnas = self.repo.columnas_tabla(self.config.proyecto, dataset, vista)
        log.info("Dominio %s: %s reglas, vista %s con %s columnas (run %s)",
                 dominio.nombre, len(reglas), vista_fqn, len(columnas), run_id)

        # 1. Catálogo base (determinístico, sin costo de IA).
        tecnicas: list[ReglaTecnica | None] = [self._traducir_catalogo(r) for r in reglas]
        pendientes_ia = [i for i, t in enumerate(tecnicas) if t is None]

        # 2. Listas de referencia contra los datos reales (consultas a BigQuery en paralelo).
        if columnas and self.config.conciliar_listas and hasattr(self.repo, "valores_distintos"):
            listas = [t for t in tecnicas if t is not None and t.valida and t.expectativa == "set_expectation"]
            self._en_paralelo(lambda t: conciliar_valores(
                t, self.repo.valores_distintos(self.config.proyecto, dataset, vista, t.columna)),
                listas, self.config.concurrencia_bigquery)

        # 3. Contexto de negocio por columna para Gemini: atributo, descripción y valores conocidos.
        self._enriquecer_columnas(columnas, reglas, [t for t in tecnicas if t is not None])

        # 4. Reglas complejas con Gemini, en paralelo (cada llamada conserva sus reintentos).
        if pendientes_ia:
            log.info("Enviando %s reglas a Gemini con concurrencia %s",
                     len(pendientes_ia), self.config.concurrencia_gemini)
            resultados = self._en_paralelo(lambda i: self._traducir_ia(reglas[i], columnas, p.usar_ia),
                                           pendientes_ia, self.config.concurrencia_gemini)
            for i, t in zip(pendientes_ia, resultados):
                tecnicas[i] = t

        # 5. Alcance por tabla de consolidación + validación estática + dry run (en paralelo).
        def validar(t: ReglaTecnica) -> None:
            if not columnas:
                t.errores.append(f"No se encontraron columnas en la vista {vista_fqn} (¿existe?)")
                return
            if t.valida:
                alcance = self.catalogo.alcance(t.regla)
                if alcance:
                    aplicar_alcance(t, alcance)
                validar_estatico(t, columnas)
            if t.valida and hacer_dry_run:
                validar_dry_run(t, self.repo)

        self._en_paralelo(validar, tecnicas, self.config.concurrencia_bigquery)

        validas = [t for t in tecnicas if t.valida]
        ruta_yaml = None
        carpeta = f"pendientes/{dominio.slug}/{run_id}"
        if validas:
            spec = construir_spec(validas, self.config.umbral_defecto, self.config.sampling_percent)
            # Misma ruta relativa que en el proyecto Terraform: rules/<dominio>/<dominio>.yaml
            ruta_yaml = self.almacenamiento.escribir(
                f"{carpeta}/rules/{dominio.slug}/{dominio.slug}.yaml",
                serializar_yaml(spec, dominio.slug, vista_fqn, run_id),
                "application/x-yaml",
            )

        reporte = self._reporte(run_id, dominio, vista_fqn, ruta_yaml, tecnicas, time.monotonic() - inicio)
        reporte["reporte"] = self.almacenamiento.escribir(
            f"{carpeta}/reporte.json", json.dumps(reporte, ensure_ascii=False, indent=2), "application/json"
        )
        return reporte

    # ------------------------------------------------------------- interno
    def _traducir_catalogo(self, regla: ReglaFuncional) -> ReglaTecnica | None:
        """Regla resuelta por el catálogo, una regla con error, o None si debe ir a Gemini."""
        if not regla.campo:
            t = ReglaTecnica(regla=regla, origen="catalogo", expectativa="-")
            t.errores.append(f"El atributo {regla.cod_atributo} ({regla.atributo}) no tiene CAMPO_CONSOLIDACION")
            return t
        plantilla = self.catalogo.identificar(regla)
        if plantilla:
            tecnica = self.catalogo.resolver(regla, plantilla)
            if tecnica is not None:
                return tecnica
            log.info("Regla %s: plantilla %s sin parámetros extraíbles, se envía a Gemini",
                     regla.id_regla, plantilla.codigo)
        return None

    def _traducir_ia(self, regla: ReglaFuncional, columnas: list[Columna], usar_ia: bool) -> ReglaTecnica:
        if not usar_ia:
            t = ReglaTecnica(regla=regla, origen="gemini", expectativa="rowConditionExpectation")
            t.errores.append("Regla compleja: requiere Gemini y la ejecución se pidió sin IA")
            return t
        try:
            cliente = self._cliente_llm()
        except Exception as e:
            t = ReglaTecnica(regla=regla, origen="gemini", expectativa="rowConditionExpectation")
            t.errores.append(f"No fue posible inicializar Gemini: {e}")
            return t
        return generar_regla_compleja(regla, columnas, cliente, self.catalogo.ejemplos_gemini,
                                      self.catalogo.alcance(regla))

    @staticmethod
    def _en_paralelo(funcion: Callable, elementos: list, concurrencia: int) -> list:
        """map() que conserva el orden; con concurrencia 1 se ejecuta en secuencia."""
        if not elementos:
            return []
        if concurrencia <= 1 or len(elementos) == 1:
            return [funcion(e) for e in elementos]
        with ThreadPoolExecutor(max_workers=min(concurrencia, len(elementos))) as pool:
            return list(pool.map(funcion, elementos))

    @staticmethod
    def _enriquecer_columnas(columnas: list[Columna], reglas: list[ReglaFuncional],
                             tecnicas: list[ReglaTecnica]) -> None:
        atributos = {}
        for r in reglas:
            if r.campo:
                atributos.setdefault(r.campo.upper(), (r.atributo, r.des_atributo))
        valores: dict[str, list[str]] = {}
        for t in tecnicas:
            if t.valida and t.expectativa == "set_expectation" and t.columna:
                valores.setdefault(t.columna.upper(), list(t.parametros_expectativa.get("values", [])))
        for c in columnas:
            if c.nombre.upper() in atributos:
                c.atributo, c.descripcion = atributos[c.nombre.upper()]
            if c.nombre.upper() in valores:
                c.valores_conocidos = valores[c.nombre.upper()]

    @staticmethod
    def _reporte(run_id, dominio, vista, ruta_yaml, tecnicas: list[ReglaTecnica], segundos) -> dict[str, Any]:
        total = len(tecnicas)
        catalogo = sum(1 for t in tecnicas if t.origen == "catalogo" and t.valida)
        gemini = sum(1 for t in tecnicas if t.origen == "gemini")
        validas = sum(1 for t in tecnicas if t.valida)
        return {
            "run_id": run_id,
            "dominio": dominio.nombre,
            "cod_dominio": dominio.codigo,
            "vista": vista,
            "yaml": ruta_yaml,
            "fecha_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "estado": "OK" if validas == total else ("CON_ERRORES" if validas else "FALLIDO"),
            # Jenkins solo debería copiar el YAML a rules/ del repo Terraform si esto es true.
            "apto_para_promocion": bool(validas) and validas == total,
            "metricas": {
                "reglas_total": total,
                "reglas_catalogo": catalogo,
                "reglas_gemini": gemini,
                "reglas_validas": validas,
                "reglas_invalidas": total - validas,
                "porcentaje_sin_ia": round(100 * (total - gemini) / total, 1) if total else 0.0,
                "segundos_ejecucion": round(segundos, 2),
                "segundos_promedio_por_regla": round(segundos / total, 2) if total else 0.0,
            },
            "reglas": [
                {
                    "cod_atributo": t.regla.cod_atributo,
                    "atributo": t.regla.atributo,
                    "cod_regla": t.regla.cod_regla,
                    "nom_regla": t.regla.nom_regla,
                    "name_yaml": nombre_regla(t),
                    "campo_consolidacion": t.regla.campo,
                    "tabla_consolidacion": t.regla.tabla_consolidacion,
                    "descripcion": t.regla.descripcion,
                    "criticidad": t.regla.criticidad,
                    "origen": t.origen,
                    "plantilla": t.plantilla,
                    "dimension": t.dimension,
                    "expectativa": t.expectativa,
                    "parametros": t.parametros_expectativa,
                    "explicacion_ia": t.explicacion,
                    "confianza_ia": t.confianza,
                    "casos_prueba_ia": t.casos_prueba,
                    "valida": t.valida,
                    "errores": t.errores,
                    "advertencias": t.advertencias,
                }
                for t in tecnicas
            ],
        }
