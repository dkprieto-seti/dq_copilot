"""Dobles de prueba (sin GCP)."""
from dq_copilot.modelos import Columna, Dominio, ReglaFuncional, slug_dominio

COLUMNAS = [
    Columna("NUM_POLIZA", "STRING"),
    Columna("NOM_POLIZA", "STRING"),
    Columna("DES_CONDICION_PARTICIPANTE", "STRING"),
    Columna("VAL_PORCENTAJE_INVALIDEZ", "STRING"),
    Columna("COD_TIPO_DOCUMENTO", "STRING"),
    Columna("NUM_DOCUMENTO", "STRING"),
    Columna("VAL_IBL", "STRING"),
    Columna("DAT_FECHA_DICTAMEN", "STRING"),
    Columna("TIPO_PAGO", "STRING"),
]

DOMINIOS = [Dominio(1, "Clientes", "productivo"), Dominio(2, "Pólizas", "productivo"),
            Dominio(7, "Novedades No Valorables", "construccion")]


def regla(cod_regla="R1", nom_regla="no-nulo", descripcion="El campo no puede estar vacio o ser nulo",
          campo="NUM_POLIZA", dimension="COMPLETITUD", umbral=100, cod_atributo=2001, dominio="Pólizas",
          observaciones=None):
    return ReglaFuncional(cod_dominio=2, dominio=dominio, cod_atributo=cod_atributo, atributo=f"Atributo {cod_atributo}",
                          cod_regla=cod_regla, nom_regla=nom_regla, dimension=dimension, descripcion=descripcion,
                          campo=campo, tabla_consolidacion="TBL_POLIZA_SEGUROS", umbral=umbral,
                          observaciones=observaciones, proyecto="asu-data-dev",
                          dataset=f"gcp_ds_asu_zona_consumo_interno_dominio_{slug_dominio(dominio)}_dev",
                          tabla=f"VW_{slug_dominio(dominio).upper()}")


class RepoFalso:
    def __init__(self, reglas, columnas=None, errores_dry_run=None):
        self.reglas = reglas
        self.columnas = COLUMNAS if columnas is None else columnas
        self.errores_dry_run = errores_dry_run or {}
        self.consultas_dry_run = []
        self.vistas_consultadas = []

    def listar_dominios(self):
        return DOMINIOS

    def resolver_dominio(self, valor):
        for d in DOMINIOS:
            if str(d.codigo) == str(valor) or d.slug == slug_dominio(str(valor)):
                return d
        return None

    def leer_reglas(self, dominio):
        return [r for r in self.reglas if slug_dominio(r.dominio) == dominio.slug]

    def columnas_tabla(self, proyecto, dataset, tabla):
        self.vistas_consultadas.append(f"{proyecto}.{dataset}.{tabla}")
        return self.columnas

    def valores_distintos(self, proyecto, dataset, tabla, columna, limite=500):
        return self.valores.get(columna, []) if hasattr(self, "valores") else []

    def dry_run(self, sql):
        self.consultas_dry_run.append(sql)
        for fragmento, error in self.errores_dry_run.items():
            if fragmento in sql:
                raise ValueError(error)


class LLMFalso:
    def __init__(self, respuesta=None, error=None):
        self.respuesta = respuesta
        self.error = error
        self.prompts = []

    def generar(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.respuesta


class AlmacenamientoMemoria:
    def __init__(self):
        self.archivos = {}

    def escribir(self, ruta, contenido, tipo):
        self.archivos[ruta] = contenido
        return f"mem://{ruta}"
