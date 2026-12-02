import os

import pytest

from dq_copilot.catalogo import CatalogoPlantillas, extraer_lista, extraer_longitud
from tests.dobles import regla

RUTA = os.path.join(os.path.dirname(__file__), "..", "catalogo", "catalogo_base.yaml")


@pytest.fixture(scope="module")
def catalogo():
    return CatalogoPlantillas.cargar(RUTA)


@pytest.mark.parametrize("nom_regla,descripcion,codigo", [
    ("no-nulo", "El campo no puede estar vacio o ser nulo", "NO_NULO"),
    ("fecha-no-nula", "La fecha no puede ser nula", "NO_NULO"),
    ("va-dato-numerico", "El campo debe ser numérico", "DATO_NUMERICO"),
    ("no-numerico", "El campo no debe contener datos númericos", "NO_NUMERICO"),
    ("va-formato-fecha", "Validar tipo de campo Fecha", "FORMATO_FECHA"),
    ("lista-referencia", "Valida los valores de la lista de referencia (CC , TI, RCN)", "LISTA_REFERENCIA"),
    ("va-lista-estado", "Validar con lista de referencia: Vigente, Aceptada", "LISTA_REFERENCIA"),
    ("longitud", "Validar longitud mínima (5) y máxima (18) del número de documento", "LONGITUD"),
    # NOM_REGLA propio, se reconoce por la descripción:
    ("va-genero", "Valida los valores de la lista de referencia (Masculino, Femenino)", "LISTA_REFERENCIA"),
])
def test_identifica_por_nombre_o_descripcion(catalogo, nom_regla, descripcion, codigo):
    assert catalogo.identificar(regla(nom_regla=nom_regla, descripcion=descripcion)).codigo == codigo


@pytest.mark.parametrize("nom_regla,descripcion", [
    ("no-nulo-condicional", "SI el tipo de Incremento es Valor, el campo es obligatorio"),
    ("va-longitud", "La longitud del código debe ser de máximo 12 digitos, aplica cuando el tipo de embargo es Judicial"),
    ("va-porc-invalidez", "Si la cobertura de ingreso es sobrevivencia, el participante no debe tener porcentaje de invalidez"),
    ("va-unico", "El número del embargo no se debe repetir para el mismo número de identificación del participante"),
    ("va-lista-subestado", "Valida que el subestado corresponda con el estado del caso"),
])
def test_reglas_complejas_van_a_gemini(catalogo, nom_regla, descripcion):
    assert catalogo.identificar(regla(nom_regla=nom_regla, descripcion=descripcion)) is None


def test_si_o_no_no_es_condicional(catalogo):
    r = regla(nom_regla="va-lista-indicador", descripcion="Los valores que puede tomar son: Si o No")
    t = catalogo.resolver(r, catalogo.identificar(r))
    assert t.parametros_expectativa == {"values": ["Si", "No"]}


def test_sin_campo_va_a_gemini(catalogo):
    assert catalogo.identificar(regla(campo=None)) is None


@pytest.mark.parametrize("texto,esperado", [
    ("Valida los valores de la lista de referencia (CC , TI, RCN, CE, Pasaporte, PEP, NIT) ",
     ["CC", "TI", "RCN", "CE", "Pasaporte", "PEP", "NIT"]),
    ("Validar con lista de referencia: \nSobrevivencia\nInvalidez\nVejez", ["Sobrevivencia", "Invalidez", "Vejez"]),
    ("Valores que puede tomar: fallecimiento, inválidez, vejez", ["fallecimiento", "inválidez", "vejez"]),
    ("Valida la lista de referencia", None),
])
def test_extraer_lista(texto, esperado):
    assert extraer_lista(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Validar longitud mínima (5) y máxima (18) del número de documento", {"minimo": 5, "maximo": 18}),
    ("Validar longitud máxima de 15 digitos en total y minima de: 10", {"minimo": 10, "maximo": 15}),
    ("La longitud del número de proceso debe ser 23 digitos", {"minimo": 23, "maximo": 23}),
    ("El valor no puede contener más de 10 digitos", {"maximo": 10}),
    ("Validar la longitud", None),
])
def test_extraer_longitud(texto, esperado):
    assert extraer_longitud(texto) == esperado


def test_resolver_sigue_estilo_del_equipo(catalogo):
    r = regla(nom_regla="va-dato-numerico", descripcion="El campo debe ser numérico", campo="VAL_IBL",
              dimension="VALIDEZ")
    t = catalogo.resolver(r, catalogo.identificar(r))
    assert t.parametros_expectativa["sqlExpression"] == "SAFE_CAST(VAL_IBL AS FLOAT64) IS NOT NULL OR VAL_IBL IS NULL"
    assert t.ignore_null is False and t.dimension == "VALIDITY"


def test_lista_sin_valores_extraibles_devuelve_none(catalogo):
    r = regla(nom_regla="lista-referencia", descripcion="Valida la lista de referencia de ciudades")
    assert catalogo.resolver(r, catalogo.identificar(r)) is None


def test_alcance_por_tabla_consolidacion(catalogo):
    from dq_copilot.catalogo import aplicar_alcance

    r = regla(nom_regla="va-lista-opcion-menu", descripcion="Lista de referencia: A, B'C", campo="DES_OPCION_MENU")
    r.tabla_consolidacion = "TBL_LOG_IVR_OPERACIONES"
    t = catalogo.resolver(r, catalogo.identificar(r))
    aplicar_alcance(t, catalogo.alcance(r))
    assert t.expectativa == "rowConditionExpectation" and t.ignore_null is False
    assert t.parametros_expectativa["sqlExpression"] == (
        "NOT COALESCE(CANAL = 'LLAMADAS', FALSE) OR (DES_OPCION_MENU IS NULL OR DES_OPCION_MENU IN ('A', 'B\\'C'))")


def test_conciliar_valores_con_datos_reales(catalogo):
    from dq_copilot.catalogo import conciliar_valores

    r = regla(nom_regla="va-lista-origen", descripcion="Valores que puede tomar: fallecimiento, inválidez, vejez")
    t = catalogo.resolver(r, catalogo.identificar(r))
    conciliar_valores(t, ["Fallecimiento", "Invalidez", "Retiro"])
    assert t.parametros_expectativa["values"] == ["Fallecimiento", "Invalidez", "vejez"]
    assert "inválidez -> Invalidez" in t.advertencias[0] and "vejez" in t.advertencias[1]
