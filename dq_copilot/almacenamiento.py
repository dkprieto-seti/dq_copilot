"""Escritura de resultados en Cloud Storage o en disco local.

Estructura de salida (cada ejecución en una carpeta nueva, versionada por run_id):

    <prefijo>/pendientes/<dominio>/<run_id>/<proyecto>.<dataset>.<tabla>.yaml
    <prefijo>/pendientes/<dominio>/<run_id>/reporte.json

El copiloto nunca escribe en <prefijo>/aprobados/. La promoción a esa carpeta
la hace la revisión humana / el pipeline de Jenkins, de modo que una ejecución
con reglas inválidas no reemplaza la última configuración aprobada.
"""
from __future__ import annotations

import os
from typing import Protocol


class Almacenamiento(Protocol):
    def escribir(self, ruta_relativa: str, contenido: str, tipo: str) -> str: ...


class AlmacenamientoGCS:
    def __init__(self, bucket: str, prefijo: str, cliente=None):
        from google.cloud import storage

        self._bucket = (cliente or storage.Client()).bucket(bucket)
        self._nombre_bucket = bucket
        self._prefijo = prefijo.strip("/")

    def escribir(self, ruta_relativa: str, contenido: str, tipo: str) -> str:
        objeto = f"{self._prefijo}/{ruta_relativa}"
        blob = self._bucket.blob(objeto)
        # if_generation_match=0: falla si el objeto ya existe (nunca se sobrescribe una ejecución).
        blob.upload_from_string(contenido, content_type=tipo, if_generation_match=0)
        return f"gs://{self._nombre_bucket}/{objeto}"


class AlmacenamientoLocal:
    def __init__(self, directorio: str):
        self._dir = directorio

    def escribir(self, ruta_relativa: str, contenido: str, tipo: str) -> str:
        ruta = os.path.join(self._dir, ruta_relativa)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(contenido)
        return ruta
