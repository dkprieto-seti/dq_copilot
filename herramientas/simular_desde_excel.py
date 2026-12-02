"""Simulación del copiloto SIN BigQuery ni Gemini, directo desde el Excel.

Sirve para medir qué parte de las reglas resuelve el catálogo y comparar contra
los YAML actuales del proyecto Terraform antes de desplegar.

    python herramientas/simular_desde_excel.py "Dominios de Datos y Reglas de Calidad.xlsx" ./Automatizacion ./salida_simulacion

Supuestos: hojas 'REGLAS DE CALIDAD DOMINIO' y 'ATRIBUTOS' con encabezado en la fila 5;
las columnas de cada vista se aproximan con los CAMPO_CONSOLIDACION del dominio y las
columnas que aparecen en su YAML actual. Las reglas complejas quedan como pendientes (sin IA).
"""
import sys, glob, collections, re
sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__))))
import pandas as pd, yaml
from dq_copilot.catalogo import CatalogoPlantillas
from dq_copilot.config import Config
from dq_copilot.modelos import ReglaFuncional, Columna, Dominio, slug_dominio
from dq_copilot.orquestador import CopilotoDQ, ParametrosEjecucion
from dq_copilot.almacenamiento import AlmacenamientoLocal

F = sys.argv[1]; TF = sys.argv[2]; OUT = sys.argv[3]
r = pd.read_excel(F, sheet_name='REGLAS DE CALIDAD DOMINIO', header=None, skiprows=5)
r.columns = ['cd','dom','ca','atr','cr','dim','regla','desc','umbral','estado','fecha','obs']
r = r[pd.to_numeric(r.cd, errors='coerce').notna()]
a = pd.read_excel(F, sheet_name='ATRIBUTOS', header=None, skiprows=5).iloc[:, :13]
a.columns = ['cd','dom','ca','atr','crit','fuente','desc','resp','gest','to','co','tc','cc']
a = a[pd.to_numeric(a.cd, errors='coerce').notna()]
m = r.merge(a[['cd','ca','tc','cc','crit']], on=['cd','ca'], how='left')
m = m[m.estado.astype(str) != '0']
nan = lambda v: None if pd.isna(v) else v
dominios = [Dominio(int(c), n) for c, n in m[['cd','dom']].drop_duplicates().values]

existentes = {}
for f in glob.glob(f'{TF}/rules/*/*.yaml'):
    existentes[f.split('/')[-2]] = yaml.safe_load(open(f))['rules']

class Repo:
    def listar_dominios(self): return dominios
    def resolver_dominio(self, v):
        return next((d for d in dominios if d.slug == slug_dominio(v)), None)
    def leer_reglas(self, d):
        cfg = Config(); ds, t = cfg.vista_dominio(d.slug)
        return [ReglaFuncional(int(x.cd), x.dom, int(x.ca), x.atr, x.cr, str(x.regla), nan(x.dim), str(nan(x.desc) or ''),
                nan(x.cc), nan(x.tc), nan(x.umbral), None, nan(x.crit), nan(x.obs), cfg.proyecto, ds, t)
                for x in m[m.cd == d.codigo].itertuples()]
    def columnas_tabla(self, p, ds, t):
        slug = t[3:].lower()
        cols = set(m[m.dom.map(slug_dominio) == slug].cc.dropna())
        cols |= {c for rr in existentes.get(slug, []) for c in re.findall(r'\b[A-Z][A-Z0-9_]{2,}\b', str(rr))}
        return [Columna(c, 'STRING') for c in cols]
    def dry_run(self, sql): pass

cop = CopilotoDQ(Config(validar_dry_run=False), Repo(), CatalogoPlantillas.cargar(Config().ruta_catalogo),
                 AlmacenamientoLocal(OUT))
tot = collections.Counter(); difs = []
for d in dominios:
    rep = cop.ejecutar(ParametrosEjecucion(dominio=d.slug, usar_ia=False))
    mt = rep['metricas']
    sin_campo = sum(1 for x in rep['reglas'] if any('CAMPO_CONSOLIDACION' in e for e in x['errores']))
    print(f"{d.nombre:<25} total={mt['reglas_total']:>3} catalogo={mt['reglas_catalogo']:>3} gemini={mt['reglas_gemini']:>3} sin_campo={sin_campo}")
    tot.update(catalogo=mt['reglas_catalogo'], gemini=mt['reglas_gemini'], total=mt['reglas_total'], sin_campo=sin_campo)
    # comparar reglas de catálogo contra YAML actual (mismo campo y mismo name)
    actuales = {(x.get('column'), x.get('name')): x for x in existentes.get(d.slug, [])}
    for x in rep['reglas']:
        if x['origen'] != 'catalogo' or not x['valida']: continue
        act = actuales.get((x['campo_consolidacion'], x['name_yaml']))
        if not act: tot['catalogo_sin_par'] += 1; continue
        tot['comparadas'] += 1
        mio = x['parametros']; k = [kk for kk in act if 'xpectation' in kk][0]
        suyo = act[k] or {}
        igual = (mio.get('values') == suyo.get('values')) if 'values' in mio else \
                (re.sub(r'\s+','',str(mio.get('sqlExpression','')).upper()) == re.sub(r'[\s`]+','',str(suyo.get('sqlExpression', suyo.get('sql_expression',''))).upper())) if mio else True
        if igual: tot['iguales'] += 1
        else: difs.append((d.slug, x['campo_consolidacion'], x['name_yaml'], mio, suyo))
print(dict(tot))
for dd in difs[:25]: print('DIF', dd)
