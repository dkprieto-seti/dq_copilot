# DQ Copilot – Asistente de Calidad de Datos

DQ Copilot automatiza la conversión de reglas de calidad escritas por negocio en lenguaje natural a configuraciones técnicas compatibles con Dataplex Data Quality.

Lee las reglas y los metadatos de las tablas desde BigQuery. Resuelve las reglas estándar con un catálogo de plantillas reutilizables y usa Gemini (Vertex AI) solo para las reglas complejas que no tienen una plantilla aplicable. Después valida columnas, tipos de datos, expresiones SQL y estructura, y genera los archivos YAML que se guardan en Cloud Storage para revisión humana antes de desplegarse con Jenkins y Terraform.

**Objetivo:** reducir el tiempo de implementación de las reglas, estandarizar su generación y conservar la trazabilidad, sin despliegues autónomos de reglas sin aprobación humana.

> **⚠️ Nota importante:** Este asistente no puede ejecutarse en cualquier ambiente. Utiliza información del cliente y sus datos de entrada (reglas, metadatos y tablas) pertenecen al cliente, por lo que solo es funcional dentro del ambiente del cliente.

Genera `rules/<dominio>/<dominio>.yaml`, el archivo que lee el proyecto Terraform `Automatizacion`
(`rules_file_parsing.tf` + `dataplex_calidad.tf`), para **un dominio por ejecución**.

- **Fuente:** `TBL_REGLAS_CALIDAD` cruzada con `TBL_ATRIBUTOS_DOMINIO` (dataset `gcp_ds_asu_dominio_datos_dev`).
  La columna del YAML es `CAMPO_CONSOLIDACION`; el nombre de la regla es `NOM_REGLA`; el umbral es `UMBRAL / 100`.
- **Vista evaluada:** `gcp_ds_asu_zona_consumo_interno_dominio_<dominio>_<entorno>.VW_<DOMINIO>`, igual que en `terraform.tfvars`.
  Contra ella se validan las columnas y se hace el dry run.
- **Reglas estándar → catálogo base** (`catalogo/catalogo_base.yaml`), según `NOM_REGLA` o la descripción.
- **Reglas complejas → Gemini en Vertex AI**, con ejemplos reales del proyecto y las convenciones del equipo.
- **Salida:** `gs://<bucket>/dq_copilot/pendientes/<dominio>/<run_id>/rules/<dominio>/<dominio>.yaml` + `reporte.json`.
  La carpeta `rules/` se puede copiar tal cual al repositorio de Terraform después de la revisión.

## Resultado sobre el Excel actual (simulación sin IA)

| Dominio | Reglas activas | Catálogo | Gemini | Sin CAMPO_CONSOLIDACION |
|---|---:|---:|---:|---:|
| Clientes | 59 | 38 | 21 | 0 |
| Pólizas | 65 | 43 | 22 | 0 |
| Seguro Previsional | 42 | 29 | 13 | 0 |
| Cotizaciones | 41 | 36 | 5 | 0 |
| Novedades Valorables | 45 | 28 | 17 | 0 |
| Canales | 46 | 45 | 1 | 0 |
| Novedades No Valorables | 93 | 0 | 0 | 93 |
| **Total** | **391** | **219 (73 % de las que tienen campo)** | **79** | **93** |

Se reproduce con `herramientas/simular_desde_excel.py`. Ejemplo de salida: `ejemplos/polizas_solo_catalogo.yaml` y `ejemplos/reporte_polizas.json`.

## Cómo decide catálogo o Gemini

1. Si `DES_REGLA` es condicional o multi-campo (`si el…`, `cuando`, `excepto`, `aplica`, `para el mismo`, `suma`…) → Gemini.
2. Si `NOM_REGLA` es conocido → plantilla: `no-nulo`, `va-dato-numerico`/`dato-numerico`, `no-numerico`,
   `va-formato-fecha`/`formato-fecha`, `formato-email`, `lista-referencia`/`va-lista-*`, `longitud`/`va-longitud`, `va-unico`.
3. Si no, se reconoce por la descripción (p. ej. `va-genero` con "lista de referencia (Masculino, Femenino)").
4. Listas y longitudes toman sus parámetros de la descripción. Si no se pueden extraer con seguridad → Gemini.

Gemini puede responder tres tipos de regla: `rowConditionExpectation` (fila a fila), `tableConditionExpectation`
(agregado de toda la vista) y `sqlAssertion` (agregado por grupo, p. ej. "la suma de porcentajes por póliza debe ser 100":
`SELECT NUM_POLIZA FROM ${data()} GROUP BY NUM_POLIZA HAVING ...`). La aserción solo puede leer `${data()}` y se valida
con dry run contra la vista. `rules_file_parsing.tf` ya lee `sqlAssertion`.

Para relacionar términos de negocio con columnas, Gemini recibe por cada columna de la vista su `NOM_ATRIBUTO`,
`DES_ATRIBUTO` y los valores conocidos por las listas de referencia del mismo dominio (p. ej. DES_ESTADO: Vigente, Anulada…).

**Paralelismo:** las llamadas a Gemini van en paralelo (`GEMINI_CONCURRENCIA`, por defecto 8) y cada una conserva sus
reintentos con backoff y jitter (`GEMINI_MAX_REINTENTOS`). El dry run y la lectura de valores de listas también van en
paralelo (`BQ_CONCURRENCIA`, por defecto 8). Con `1` se vuelve a la ejecución secuencial. Si aparecen errores 429 de cuota
de Vertex AI, baja `GEMINI_CONCURRENCIA`.

Ajustes automáticos:
- **Listas contra los datos:** los valores extraídos del Excel se comparan con los valores reales de la vista y se corrigen
  mayúsculas y tildes (`inválidez` → `Invalidez`). Lo que no aparece en los datos queda como advertencia en el reporte.
- **Alcance por tabla de consolidación:** en vistas que unen varias fuentes (Canales), cada regla se limita a las filas de su
  fuente: `NOT COALESCE(CANAL = 'LLAMADAS', FALSE) OR (<regla>)`. Se configura en `alcance_por_tabla_consolidacion` del catálogo.

## Ejecución

El dominio es obligatorio y acepta el código (`2`), el nombre (`Pólizas`) o la carpeta (`polizas`).

```bash
# Cloud Function
curl -X POST "$URL" -H "Authorization: bearer $(gcloud auth print-identity-token)" \
  -H "Content-Type: application/json" -d '{"dominio": "polizas"}'

# Consola
pip install -r requirements.txt
python -m dq_copilot.cli --listar-dominios
python -m dq_copilot.cli --dominio polizas --salida-local ./salida
python -m dq_copilot.cli --dominio 2 --sin-ia

# Pruebas
pip install -r requirements-dev.txt && pytest --cov=dq_copilot
```

## Reporte (`reporte.json`)

`estado` (OK / CON_ERRORES / FALLIDO), `apto_para_promocion` (Jenkins solo debería copiar el YAML al repo si es `true`),
métricas de la sección 9 (total, catálogo, Gemini, % sin IA, tiempo promedio por regla) y, por regla: atributo,
`CAMPO_CONSOLIDACION`, `TABLA_CONSOLIDACION`, origen, SQL, confianza de Gemini, casos de prueba, errores y advertencias.
Las reglas inválidas no entran al YAML. El copiloto nunca escribe en la ruta aprobada.

## Despliegue

```bash
gcloud functions deploy dq-copilot \
  --gen2 --runtime=python312 --region=us-east1 \
  --source=. --entry-point=dq_copilot --trigger-http --no-allow-unauthenticated \
  --memory=512Mi --timeout=540s \
  --service-account=<cuenta-de-servicio> \
  --set-env-vars=GCP_PROJECT=asu-data-dev,ENTORNO=dev,GCS_BUCKET_SALIDA=gcp-bck-asu-calidad-datos-dev
```

Roles de la cuenta de servicio: `roles/bigquery.jobUser`; `roles/bigquery.dataViewer` sobre el dataset de gobierno y los
datasets de las vistas; `roles/aiplatform.user`; `roles/storage.objectCreator` sobre el bucket de salida.

Variables opcionales (ver `dq_copilot/config.py`): `BQ_DATASET_METADATOS`, `BQ_TABLA_REGLAS`, `BQ_TABLA_ATRIBUTOS`,
`BQ_TABLA_DOMINIOS`, `PATRON_DATASET_VISTA`, `PATRON_TABLA_VISTA`, `ESTADOS_REGLA_EXCLUIDOS` (por defecto `0`),
`CONCILIAR_LISTAS`, `VALIDAR_DRY_RUN`, `GEMINI_CONCURRENCIA`, `BQ_CONCURRENCIA`, `GEMINI_MODEL`, `VERTEX_LOCATION`, `CATALOGO_PLANTILLAS`, `SAMPLING_PERCENT`.
