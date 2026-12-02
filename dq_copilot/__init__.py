"""DQ Copilot: generación de reglas Dataplex Data Quality a partir de reglas funcionales."""
from __future__ import annotations

from .config import Config
from .orquestador import CopilotoDQ, DominioNoEncontrado, DominioSinReglas, ParametrosEjecucion

__all__ = ["Config", "CopilotoDQ", "DominioNoEncontrado", "DominioSinReglas", "ParametrosEjecucion", "construir_copiloto"]


def construir_copiloto(config: Config | None = None, directorio_local: str | None = None) -> CopilotoDQ:
    """Arma el copiloto con las implementaciones reales de GCP.

    directorio_local: si se indica, los YAML se escriben en disco en lugar de Cloud Storage
    (útil para probar desde la consola con credenciales de BigQuery/Vertex).
    """
    from .almacenamiento import AlmacenamientoGCS, AlmacenamientoLocal
    from .catalogo import CatalogoPlantillas
    from .gemini import ClienteGeminiVertex
    from .repositorio import RepositorioBigQuery

    config = config or Config()
    almacenamiento = (
        AlmacenamientoLocal(directorio_local)
        if directorio_local
        else AlmacenamientoGCS(config.bucket_salida, config.prefijo_salida)
    )
    return CopilotoDQ(
        config=config,
        repositorio=RepositorioBigQuery(config),
        catalogo=CatalogoPlantillas.cargar(config.ruta_catalogo),
        almacenamiento=almacenamiento,
        fabrica_llm=lambda: ClienteGeminiVertex(
            config.proyecto, config.region_vertex, config.modelo_gemini, config.max_reintentos_gemini
        ),
    )
