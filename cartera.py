# -*- coding: utf-8 -*-
"""
Motor multi-activo de planificación y rebalanceo de cartera.

Sustituye al modelo binario RF/RV de `simulador.py`, que se conserva como
referencia y oráculo del test de regresión N=2.

Dos modos de ejecución:
    python cartera.py --modo planificar [--forzar]
    python cartera.py --modo rebalanceo [--forzar] [--cerrar]
    python cartera.py --test

`planificar` simula y escribe `politica.json` (pesos objetivo, bandas, suelos).
`rebalanceo` NO simula: lee `estado.json` + `politica.json` y emite las órdenes
del mes. Esa separación es lo que evita que los pesos se muevan por ruido de
bootstrap cada vez que se revisa la cartera.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sys
from datetime import date, datetime

DEPENDENCIAS = ("numpy", "pandas", "yfinance", "matplotlib")


def _sin_dependencias(faltan):
    """Sale con un mensaje útil en vez de un traceback a mitad de la descarga."""
    print("=" * 78)
    print("FALTAN LIBRERÍAS PARA PODER SIMULAR")
    print("=" * 78)
    print(f"  intérprete : {sys.executable}")
    print(f"  falta     : {', '.join(faltan)}")
    print()
    print("  Instálalas con este comando, en la misma terminal:")
    print(f"    {os.path.basename(sys.executable)} -m pip install {' '.join(faltan)}")
    print()
    print("  O mejor, en un entorno propio para no tocar tu instalación:")
    print("    python -m venv .venv")
    print("    source .venv/bin/activate")
    print("    pip install numpy pandas yfinance matplotlib")
    raise SystemExit(2)


try:
    import numpy as np
    import pandas as pd
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker as mtick
except ModuleNotFoundError as error:
    _sin_dependencias([error.name])

try:
    import yfinance as yf
except ImportError:
    yf = None

try:
    RAIZ = os.path.dirname(os.path.abspath(__file__))
except NameError:          # pegado en una celda de Colab: no hay __file__
    RAIZ = os.getcwd()
DIR_ENTRADA = os.path.join(RAIZ, "entrada")
DIR_SALIDA = os.path.join(RAIZ, "salida")
DIR_GRAFICOS = os.path.join(DIR_SALIDA, "graficos")
RUTA_POLITICA = os.path.join(DIR_SALIDA, "politica.json")
RUTA_ESTADO = os.path.join(DIR_SALIDA, "estado.json")
RUTA_HISTORIAL = os.path.join(DIR_SALIDA, "historial.csv")
RUTA_INFORME = os.path.join(DIR_SALIDA, "informe.md")
RUTA_RESULTADO = os.path.join(DIR_SALIDA, "resultado.json")
RUTA_ACTIVOS_CSV = os.path.join(DIR_ENTRADA, "activos.csv")
RUTA_APORTACIONES = os.path.join(DIR_ENTRADA, "aportaciones.csv")
RUTA_PARAMETROS = os.path.join(DIR_ENTRADA, "parametros.json")


def asegurar_carpetas():
    """Crea entrada/ y salida/, y mueve lo que quedó en la raíz."""
    for d in (DIR_ENTRADA, DIR_SALIDA, DIR_GRAFICOS):
        os.makedirs(d, exist_ok=True)
    for viejo, nuevo in (("politica.json", RUTA_POLITICA),
                         ("estado.json", RUTA_ESTADO),
                         ("historial.csv", RUTA_HISTORIAL),
                         ("informe.md", RUTA_INFORME)):
        v = os.path.join(RAIZ, viejo)
        if os.path.exists(v) and not os.path.exists(nuevo):
            os.replace(v, nuevo)

# ============================================================
# 1. CONFIGURACIÓN TEMPORAL
# ============================================================
PERIODO = "M"                      # "M" mensual (operativa), "A" anual (regresión)
SESIONES_POR_PERIODO = {"M": 21, "A": 252}[PERIODO]
SESIONES_POR_ANIO = 252
FACTOR_TIEMPO = SESIONES_POR_PERIODO / SESIONES_POR_ANIO

HORIZONTE = {"M": 120, "A": 12}[PERIODO]  # mensual: 10 años; anual: 12 años
N_PERIODOS_BLOQUE = SESIONES_POR_ANIO // SESIONES_POR_PERIODO

V_INICIAL = 1_000.0
PLAN_ANUAL = {0: 100.0, 1: 100.0, 2: 100.0}   # aportaciones por año natural
TOTAL_COMPROMETIDO = V_INICIAL + sum(PLAN_ANUAL.values())

# Suelos de riesgo, expresados sobre el capital comprometido
P10_FLOOR_FRAC = 1.00
TAIL_FLOOR_FRAC = 0.60

# Garantía principal: probabilidad de no perder el capital comprometido en un
# plazo concreto. Es la restricción que de verdad manda; los suelos P10/CVaR
# de arriba actúan sobre el horizonte completo y rara vez filtran.
HORIZONTE_GARANTIA = 120     # periodos (meses) en los que se exige la garantía
PROB_GARANTIA = 0.90
# Margen de selección: no se elige una cartera que cumpla justo en el límite,
# porque el 90,0% medido con 10.000 escenarios tiene ±0,3% de error de muestreo.
MARGEN_GARANTIA = 0.01

COSTE_TRASPASO = 0.0
BANDA_DEFECTO = 0.05
DIAS_LIQUIDACION = 2

# Cadencia de la política: solo se recalcula si vence o si cambian parámetros
FREC_POLITICA_MESES = 3

N_SIMS_EXPLORACION = 1_500
N_CARTERAS_EXPLORACION = 600
N_SIMS_FINAL = 10_000
SEMILLA = 42
APORTACIONES_CSV = None
W_FIJOS = None
N_FINALISTAS = 12

FECHA_INI, FECHA_FIN = "2000-01-01", "2025-01-01"
VENTANA_COMUN_MINIMA = 500


def sesiones_por_anio():
    """Sesiones de bolsa en un año según el periodo usado."""
    return SESIONES_POR_ANIO


# ============================================================
# 2. REGISTRO DE ACTIVOS
# ============================================================
# modo='precio': retorno total del ETF/fondo, block bootstrap directo.
#   fx='EUR'      -> el precio ya está en EUR
#   fx='convertir'-> precio en divisa; se convierte el retorno a EUR con EURUSD
#   fx='cubierto' -> clase cubierta a EUR: se ignora la divisa
#                (aproximación: se asume que la cobertura neutraliza el FX)
# modo='tipos': renta fija paramétrica (carry - duración·Δy + ½·convexidad·Δy²)
#                sobre una serie de tipos `ticker` en porcentaje (^FVX = 4.23).

ACTIVOS_EUR_CORTO = [
    dict(id="RV_MUNDO",   nombre="MSCI World",        clase="RV", modo="precio",
         ticker="IWDA.AS", moneda="USD", fx="convertir",
         ter=0.0020, custodia=0.0, coste_op=0.0005, rotacion=0.05,
         arrastre=0.0, w_min=0.0, w_max=0.80, ap_min=0.0, banda=0.05),
    dict(id="RV_USA",     nombre="S&P 500",           clase="RV", modo="precio",
         ticker="^GSPC",   moneda="USD", fx="convertir",
         ter=0.0007, custodia=0.0, coste_op=0.0005, rotacion=0.05,
         arrastre=0.0, w_min=0.0, w_max=0.60, ap_min=0.0, banda=0.05),
    dict(id="RV_EUROPA",  nombre="DAX",               clase="RV", modo="precio",
         ticker="EXS1.DE", moneda="EUR", fx="EUR",
         ter=0.0016, custodia=0.0, coste_op=0.0005, rotacion=0.05,
         arrastre=0.0, w_min=0.0, w_max=0.40, ap_min=0.0, banda=0.05),
    dict(id="RV_EM",      nombre="Emergentes",        clase="RV", modo="precio",
         ticker="EEM",     moneda="USD", fx="convertir",
         ter=0.0070, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=0.10, ap_min=0.0, banda=0.05),
    dict(id="RF_IG_EUR",  nombre="Corp. IG euro",     clase="RF", modo="precio",
         ticker="IEAC.AS", moneda="EUR", fx="EUR",
         ter=0.0020, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=0.60, ap_min=0.0, banda=0.05),
    dict(id="RF_LINKER",  nombre="Ligado a inflación", clase="RF", modo="precio",
         ticker="IBCI.AS", moneda="EUR", fx="EUR",
         ter=0.0012, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=0.40, ap_min=0.0, banda=0.05),
    dict(id="RF_HY",      nombre="High yield",        clase="RF", modo="precio",
         ticker="HYG",     moneda="USD", fx="convertir",
         ter=0.0049, custodia=0.0, coste_op=0.0005, rotacion=0.15,
         arrastre=0.0, w_min=0.0, w_max=0.25, ap_min=0.0, banda=0.05),
]


# Registro por defecto: proxies de índice con historia larga. Sacrifican la
# pureza EUR (crédito y ligados son USD convertidos) pero meten 2008 dentro de
# la muestra, que es de lo que va un objetivo de cola. Incluye 17 bloques
# independientes frente a los 13 del registro de fondos EUR.
# Sin solapamiento: World ya contiene EE.UU. y Europa, así que no se repiten.
ACTIVOS_LARGO = [
    dict(id="RV_MUNDO",   nombre="MSCI World",        clase="RV", modo="precio",
         ticker="^990100-USD-STRD", moneda="USD", fx="convertir",
         ter=0.0020, custodia=0.0, coste_op=0.0005, rotacion=0.05,
         arrastre=0.0, w_min=0.0, w_max=0.90, ap_min=0.0, banda=0.05),
    dict(id="RV_EM",      nombre="Emergentes",        clase="RV", modo="precio",
         ticker="EEM",     moneda="USD", fx="convertir",
         ter=0.0070, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=0.15, ap_min=0.0, banda=0.05),
    dict(id="RF_IG",      nombre="Corp. IG (LQD)",    clase="RF", modo="precio",
         ticker="LQD",     moneda="USD", fx="convertir",
         ter=0.0014, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=0.60, ap_min=0.0, banda=0.05),
    dict(id="RF_LINKER",  nombre="Ligado infl. (TIP)", clase="RF", modo="precio",
         ticker="TIP",     moneda="USD", fx="convertir",
         ter=0.0018, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=0.40, ap_min=0.0, banda=0.05),
    dict(id="RF_HY",      nombre="High yield (HYG)",  clase="RF", modo="precio",
         ticker="HYG",     moneda="USD", fx="convertir",
         ter=0.0049, custodia=0.0, coste_op=0.0005, rotacion=0.15,
         arrastre=0.0, w_min=0.0, w_max=0.20, ap_min=0.0, banda=0.05),
    # Efectivo sin serie de precios: se modela con una tasa anual constante
    # (supuesto explícito). Es el único activo capaz de sostener una garantía
    # del 90% a 3 años, porque todo lo demás tiene duración o divisa.
    dict(id="RF_EFECTIVO", nombre="Monetario / cuenta", clase="RF", modo="fijo",
         ticker="EFECTIVO", moneda="EUR", fx="EUR", tasa=0.015,
         ter=0.0010, custodia=0.0, coste_op=0.0, rotacion=0.0,
         arrastre=0.0, w_min=0.0, w_max=1.0, ap_min=0.0, banda=0.05),
]

ACTIVOS = ACTIVOS_LARGO

# Cartera del test de regresión: debe reproducir el modelo binario de simulador.py
ACTIVOS_REGRESION = [
    dict(id="RV", nombre="S&P 500",  clase="RV", modo="precio",
         ticker="^GSPC", moneda="USD", fx="sin_convertir",
         ter=0.0012, custodia=0.0, coste_op=0.0005, rotacion=0.10,
         arrastre=0.0, w_min=0.0, w_max=1.0, ap_min=0.0, banda=BANDA_DEFECTO),
    dict(id="RF", nombre="Bono 5y USA", clase="RF", modo="tipos",
         ticker="^FVX", moneda="USD", fx="EUR", duracion=5.0, convexidad=25.0,
         ter=0.0015, custodia=0.0, coste_op=0.0005, rotacion=0.15,
         arrastre=0.0, w_min=0.0, w_max=1.0, ap_min=0.0, banda=BANDA_DEFECTO),
]


def gasto_anual(activo):
    """Misma fórmula que el script binario: TER + custodia + fricción + fiscal."""
    return (activo["ter"] + activo["custodia"]
            + activo["coste_op"] * activo["rotacion"]
            + activo["arrastre"])


def ids(activos):
    """Lista de identificadores del registro, en el mismo orden que los pesos."""
    return [a["id"] for a in activos]


def validar_registro(activos):
    """Comprueba que cada ficha tiene lo mínimo y que los ids no se repiten."""
    if not activos:
        raise ValueError("el registro de activos está vacío")
    vistos = set()
    for a in activos:
        for campo in ("id", "clase", "modo", "ticker", "fx"):
            if campo not in a:
                raise ValueError(f"activo {a.get('id')} sin campo '{campo}'")
        if a["id"] in vistos:
            raise ValueError(f"id duplicado: {a['id']}")
        vistos.add(a["id"])
        if a["modo"] not in ("precio", "tipos", "fijo"):
            raise ValueError(f"{a['id']}: modo inválido {a['modo']}")
        if a["modo"] == "tipos" and "duracion" not in a:
            raise ValueError(f"{a['id']}: modo 'tipos' requiere duración")
        if a["modo"] == "fijo" and "tasa" not in a:
            raise ValueError(f"{a['id']}: modo 'fijo' requiere tasa anual")
        if a["clase"] not in ("RV", "RF"):
            raise ValueError(f"{a['id']}: clase inválida {a['clase']}")
    suma_min = sum(a["w_min"] for a in activos)
    if suma_min > 1.0 + 1e-9:
        raise ValueError(f"Σ w_min = {suma_min:.3f} > 1: no hay cartera factible")
    return True


# Registro editable sin tocar código: si existe activos.json, manda sobre ACTIVOS.
RUTA_ACTIVOS = os.path.join(RAIZ, "activos.json")   # JSON antiguo, sigue valiendo
CAMPOS_OBLIGATORIOS = ("id", "nombre", "clase", "modo", "ticker", "moneda", "fx", "ter")
CAMPOS_OPCIONALES = dict(custodia=0.0, coste_op=0.0, rotacion=0.0, arrastre=0.0,
                         w_min=0.0, w_max=1.0, ap_min=0.0, banda=BANDA_DEFECTO,
                         duracion=0.0, convexidad=0.0, isin="")


def _leer_csv(ruta):
    """
    CSV tolerante: separador ; , o tab, BOM, coma decimal y líneas de comentario
    que empiezan por #, para poder anotar el fichero sin romperlo.
    """
    with open(ruta, encoding="utf-8-sig") as f:
        lineas = [l for l in f.read().splitlines() if not l.lstrip().startswith("#")]
    texto = "\n".join(lineas)
    cabecera = lineas[0] if lineas else ""
    sep = max((";", ",", "\t"), key=cabecera.count)
    df = pd.read_csv(io.StringIO(texto), sep=sep, dtype=str)
    df.columns = [str(c).strip().lower() for c in df.columns]
    return df


def _txt(valor):
    """Normaliza una celda de CSV a texto limpio ('' si viene vacía)."""
    if valor is None:
        return ""
    try:
        if isinstance(valor, float) and np.isnan(valor):
            return ""
    except TypeError:
        pass
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none") else texto


def _flotante(valor, defecto=0.0):
    """Acepta 0,20 / 0.20 / 20% y devuelve número."""
    t = _txt(valor).replace("%", "").replace(" ", "").replace("\u00a0", "")
    if not t:
        return defecto
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    elif "," in t:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return defecto


def _registro_desde_csv(ruta):
    """Fichas de activos en CSV. Solo id, nombre, clase y ticker son obligatorios."""
    df = _leer_csv(ruta)
    salida = []
    for _, fila in df.iterrows():
        ident = _txt(fila.get("id"))
        if not ident:
            continue
        modo = (_txt(fila.get("modo")) or "precio").lower()
        moneda = (_txt(fila.get("moneda")) or "EUR").upper()
        fx = (_txt(fila.get("fx")) or ("EUR" if moneda == "EUR" else "convertir")).lower()
        a = dict(
            id=ident,
            nombre=_txt(fila.get("nombre")) or ident,
            clase=(_txt(fila.get("clase")) or "RV").upper(),
            modo=modo,
            ticker=_txt(fila.get("ticker")),
            moneda=moneda,
            fx=fx,
            ter=_flotante(fila.get("ter_pct"), 0.20) / 100.0,
            custodia=_flotante(fila.get("custodia_pct"), 0.0) / 100.0,
            coste_op=_flotante(fila.get("coste_op_pct"), 0.0) / 100.0,
            rotacion=_flotante(fila.get("rotacion"), 0.0),
            arrastre=0.0,
            w_min=_flotante(fila.get("w_min_pct"), 0.0) / 100.0,
            w_max=_flotante(fila.get("w_max_pct"), 100.0) / 100.0,
            ap_min=0.0,
            banda=_flotante(fila.get("banda_pct"), BANDA_DEFECTO * 100) / 100.0,
            duracion=_flotante(fila.get("duracion"), 0.0),
            convexidad=_flotante(fila.get("convexidad"), 0.0),
            isin=_txt(fila.get("isin")),
        )
        if modo == "fijo":
            a["tasa"] = _flotante(fila.get("tasa_pct"), 1.5) / 100.0
        salida.append(a)
    if not salida:
        raise SystemExit(f"{ruta}: no hay ninguna fila con 'id'")
    validar_registro(salida)
    return salida


def cargar_aportaciones(ruta=None):
    """aportaciones.csv: fecha (AAAA-MM) e importe. Devuelve {mes: importe}."""
    ruta = ruta or RUTA_APORTACIONES
    if not os.path.exists(ruta):
        return None
    df = _leer_csv(ruta)
    if "fecha" not in df.columns or "importe" not in df.columns:
        raise SystemExit(f"{ruta}: hacen falta las columnas 'fecha' e 'importe'")
    filas = []
    for _, f in df.iterrows():
        fecha = _txt(f.get("fecha"))[:7]
        if len(fecha) < 7:
            continue
        filas.append((fecha, _flotante(f.get("importe"))))
    if not filas:
        return None
    base = min(f for f, _ in filas)

    def indice(mes):
        """Índice del mes dentro de la agenda de aportaciones."""
        a1, b1 = map(int, base.split("-"))
        a2, b2 = map(int, mes.split("-"))
        return (a2 - a1) * 12 + (b2 - b1)

    agenda = {}
    for mes, importe in filas:
        if importe:
            i = indice(mes)
            agenda[i] = agenda.get(i, 0.0) + importe
    return agenda


def cargar_parametros(ruta=None):
    """Lee entrada/parametros.json; {} si no existe."""
    ruta = ruta or RUTA_PARAMETROS
    return cargar_json(ruta) if os.path.exists(ruta) else {}


def aplicar_parametros():
    """Los parámetros de entrada/parametros.json mandan sobre los del código."""
    global V_INICIAL, HORIZONTE, HORIZONTE_GARANTIA, PROB_GARANTIA, MARGEN_GARANTIA
    global N_SIMS_FINAL, N_SIMS_EXPLORACION, P10_FLOOR_FRAC, TAIL_FLOOR_FRAC
    global APORTACIONES_CSV, TOTAL_COMPROMETIDO, SEMILLA
    asegurar_carpetas()
    p = cargar_parametros()
    V_INICIAL = float(p.get("capital_inicial", V_INICIAL))
    HORIZONTE = int(p.get("horizonte_meses", HORIZONTE))
    HORIZONTE_GARANTIA = int(p.get("garantia_horizonte_meses", HORIZONTE_GARANTIA))
    PROB_GARANTIA = float(p.get("garantia_probabilidad", PROB_GARANTIA))
    MARGEN_GARANTIA = float(p.get("margen_garantia", MARGEN_GARANTIA))
    N_SIMS_FINAL = int(p.get("escenarios", N_SIMS_FINAL))
    N_SIMS_EXPLORACION = int(p.get("escenarios_exploracion", N_SIMS_EXPLORACION))
    P10_FLOOR_FRAC = float(p.get("suelo_p10_frac", P10_FLOOR_FRAC))
    TAIL_FLOOR_FRAC = float(p.get("suelo_cola_frac", TAIL_FLOOR_FRAC))
    SEMILLA = int(p.get("semilla", SEMILLA))
    global W_FIJOS
    W_FIJOS = p.get("pesos_fijos") or None
    APORTACIONES_CSV = cargar_aportaciones()
    if HORIZONTE_GARANTIA > HORIZONTE:
        raise SystemExit("parametros.json: la garantía no puede ir más allá del horizonte")
    TOTAL_COMPROMETIDO = comprometido_en(HORIZONTE)


def cargar_registro(ruta=None):
    """Registro de fondos: entrada/activos.csv, luego activos.json, luego el de código."""
    if ruta is None:
        ruta = RUTA_ACTIVOS_CSV if os.path.exists(RUTA_ACTIVOS_CSV) else RUTA_ACTIVOS
    if ruta.endswith(".csv"):
        return _registro_desde_csv(ruta)
    if not os.path.exists(ruta):
        return [dict(a) for a in ACTIVOS]
    datos = cargar_json(ruta)
    if not isinstance(datos, list) or not datos:
        raise SystemExit(f"{ruta} debe contener una lista de fondos")
    salida = []
    for a in datos:
        faltan = [c for c in CAMPOS_OBLIGATORIOS if c not in a]
        if faltan:
            raise SystemExit(f"fondo {a.get('id', '?')}: faltan campos {faltan}")
        b = dict(CAMPOS_OPCIONALES)
        b.update(a)
        salida.append(b)
    validar_registro(salida)
    return salida


CABECERA_ACTIVOS = ("id;nombre;clase;ticker;modo;moneda;fx;ter_pct;"
                    "banda_pct;w_min_pct;w_max_pct;tasa_pct\n")
EJEMPLO_ACTIVOS = (
    "RV_MUNDO;MSCI World;RV;^990100-USD-STRD;precio;USD;convertir;0,20;5;0;90;\n"
    "RF_IG;Credito corporativo IG;RF;LQD;precio;USD;convertir;0,14;5;0;60;\n"
    "RF_EFECTIVO;Monetario o cuenta remunerada;RF;EFECTIVO;fijo;EUR;EUR;0,10;5;0;100;1,5\n")


def escribir_plantilla(destino=None):
    """Escribe las tres plantillas de entrada/ sin pisar lo que ya exista."""
    asegurar_carpetas()
    destino = destino or DIR_ENTRADA
    hechos = []
    ruta = os.path.join(destino, "activos.csv")
    if not os.path.exists(ruta):
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(CABECERA_ACTIVOS + EJEMPLO_ACTIVOS)
        hechos.append(ruta)
    ruta = os.path.join(destino, "aportaciones.csv")
    if not os.path.exists(ruta):
        with open(ruta, "w", encoding="utf-8") as f:
            f.write("fecha;importe\n2026-12;1000\n2027-01;100\n2027-02;100\n")
        hechos.append(ruta)
    ruta = os.path.join(destino, "parametros.json")
    if not os.path.exists(ruta):
        guardar_json(ruta, dict(capital_inicial=V_INICIAL,
                                horizonte_meses=HORIZONTE,
                                garantia_horizonte_meses=HORIZONTE_GARANTIA,
                                garantia_probabilidad=PROB_GARANTIA,
                                escenarios=N_SIMS_FINAL,
                                escenarios_exploracion=N_SIMS_EXPLORACION,
                                margen_garantia=MARGEN_GARANTIA,
                                suelo_p10_frac=P10_FLOOR_FRAC,
                                suelo_cola_frac=TAIL_FLOOR_FRAC,
                                semilla=SEMILLA))
        hechos.append(ruta)
    for r in hechos:
        print(f"  plantilla escrita: {r}")
    if not hechos:
        print("  ya existían las tres plantillas en entrada/; no se toca nada")
    return hechos


# ============================================================
# 3. DESCARGA DE DATOS
# ============================================================
def _descargar_serie(ticker, ini, fin):
    """Descarga una serie de cierre robusta a MultiIndex y a columnas vacías."""
    if yf is None:
        _sin_dependencias(["yfinance"])
    df = yf.download(ticker, start=ini, end=fin, progress=False, auto_adjust=True)
    if df is None or df.empty:
        raise ValueError(f"sin datos para {ticker}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    col = "Close" if "Close" in df.columns else df.columns[0]
    s = df[col]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    s = s.dropna()
    if s.empty:
        raise ValueError(f"serie vacía para {ticker}")
    return s


def descargar_activos(activos, ini=FECHA_INI, fin=FECHA_FIN, verbose=True):
    """
    Devuelve (retornos_eur, tipos, avisos).

    retornos_eur: DataFrame diario (fechas × N) de retornos simples en EUR
                  para modo='precio'; NaN en las columnas modo='tipos'.
    tipos       : DataFrame diario (fechas × n_rf) de niveles decimales.
    """
    precios, niveles, monedas = {}, {}, {}
    for a in activos:
        if a["modo"] == "fijo":
            continue
        s = _descargar_serie(a["ticker"], ini, fin)
        if a["modo"] == "tipos":
            niveles[a["id"]] = s / 100.0
            if not 0.0 < float(niveles[a["id"]].mean()) < 0.20:
                raise ValueError(
                    f"{a['id']}: tipos fuera de rango "
                    f"({niveles[a['id']].mean():.4f}). Revisa la escala de {a['ticker']}"
                )
        else:
            precios[a["id"]] = s

    # Divisa: una sola serie EURUSD, alineada por fecha
    necesita_fx = any(a.get("fx") == "convertir" for a in activos)
    fx = None
    if necesita_fx:
        fx = _descargar_serie("EURUSD=X", ini, fin)

    # Índice común: intersección de todas las series usadas
    indice_comun = None
    for a in activos:
        if a["modo"] == "fijo":
            continue
        s = niveles[a["id"]] if a["modo"] == "tipos" else precios[a["id"]]
        indice_comun = s.index if indice_comun is None else indice_comun.intersection(s.index)
    if fx is not None:
        indice_comun = indice_comun.intersection(fx.index)
    indice_comun = indice_comun.sort_values()

    avisos = []
    if len(indice_comun) < VENTANA_COMUN_MINIMA:
        raise ValueError(
            f"ventana común demasiado corta: {len(indice_comun)} sesiones. "
            "Algún activo empieza demasiado tarde; revisa el registro."
        )

    retornos = pd.DataFrame(index=indice_comun)
    tipos = pd.DataFrame(index=indice_comun)
    for a in activos:
        if a["modo"] == "fijo":
            retornos[a["id"]] = np.nan
            continue
        if a["modo"] == "tipos":
            # Columna presente pero vacía: mantiene la alineación con el
            # registro para que rp[:, t, i] corresponda a activos[i].
            retornos[a["id"]] = np.nan
            tipos[a["id"]] = niveles[a["id"]].reindex(indice_comun)
            continue
        p = precios[a["id"]].reindex(indice_comun)
        r = p.pct_change()
        if a.get("fx") == "convertir":
            f = fx.reindex(indice_comun)
            r = (1.0 + r) / (1.0 + f.pct_change()) - 1.0
        retornos[a["id"]] = r
        nulos = int(r.isna().sum())
        if nulos > 0.2 * len(r):
            avisos.append(f"{a['id']}: {nulos} sesiones sin dato ({nulos/len(r):.1%})")
        if float(r.abs().max()) > 0.5:
            avisos.append(f"{a['id']}: retorno diario absurdo ({r.abs().max():.1%})")

    retornos = retornos.iloc[1:]
    tipos = tipos.iloc[1:]
    return retornos, tipos, avisos


def bloques_disjuntos(n_obs, sesiones=SESIONES_POR_ANIO):
    """Cuántos bloques independientes de un año caben en la serie."""
    return max(0, (n_obs - sesiones) // sesiones)


# ============================================================
# 4. BLOCK BOOTSTRAP DE BLOQUES COMUNES, TROCEADO POR PERIODO
# ============================================================
def _retorno_periodo(ret_diarios, sesiones):
    """Retorno compuesto de las próximas `sesiones` sesiones, alineado en t."""
    c = (1.0 + ret_diarios).cumprod()
    return c.shift(-sesiones) / c - 1.0


def bootstrap(retornos, tipos, n_periodos, n_sims, seed=42,
              sesiones=SESIONES_POR_PERIODO, sesiones_bloque=SESIONES_POR_ANIO):
    """
    Remuestrea bloques de un año con el MISMO índice de fechas para todos los
    activos (preserva correlaciones cruzadas) y devuelve la serie troceada por
    periodo, no colapsada a un retorno anual.

    Devuelve dict con:
      'rp': (n_sims, n_periodos, N)  retorno de cada periodo por activo
      'yt': (n_sims, n_periodos, n_rf)  nivel de tipos al inicio del periodo
      'yn': (n_sims, n_periodos, n_rf)  nivel de tipos al final del periodo
    """
    r_per = _retorno_periodo(retornos, sesiones)
    n_obs = len(retornos)
    starts = np.arange(0, n_obs - sesiones_bloque, sesiones_bloque)
    if len(starts) == 0:
        raise ValueError(
            f"serie demasiado corta: {n_obs} sesiones, se necesitan >{sesiones_bloque}"
        )
    periodos_por_bloque = sesiones_bloque // sesiones
    n_bloques = int(np.ceil(n_periodos / periodos_por_bloque))

    rng = np.random.default_rng(seed)
    inicio = rng.choice(starts, size=(n_sims, n_bloques), replace=True)

    # Índice temporal de cada periodo simulado
    desplaz = np.arange(periodos_por_bloque) * sesiones
    idx = (inicio[:, :, None] + desplaz[None, None, :]).reshape(n_sims, -1)
    idx = idx[:, :n_periodos]
    idx = np.clip(idx, 0, n_obs - sesiones - 1)

    rp = r_per.loc[retornos.index[idx.reshape(-1)]].to_numpy().reshape(
        n_sims, n_periodos, retornos.shape[1]
    )
    esc = {"rp": rp}
    if tipos.shape[1] > 0:
        y_vals = tipos.to_numpy()
        idx_next = np.clip(idx + sesiones, 0, n_obs - 1)
        esc["yt"] = y_vals[idx]
        esc["yn"] = y_vals[idx_next]
    return esc


# ============================================================
# 5. GESTIÓN DEL PERIODO CON N ACTIVOS
# ============================================================
def gestionar_periodo(V, w, ap, activos, coste=COSTE_TRASPASO):
    """
    Aportación sin ventas + rebalanceo por bandas, para N activos.

    1. Reparte `ap` por déficit respecto al objetivo; el sobrante se prorratea
       por peso. Si no hay déficit (cartera ya en objetivo) reparte por `w`.
    2. Mueve, en neto, el importe que devuelve a objetivo a los activos fuera
       de banda. Con N=2 esto es idéntico al traspaso binario del script previo.

    Devuelve (V, compras, traspasos) con traspasos > 0 = recibido.
    """
    V = np.atleast_2d(np.asarray(V, dtype=float))
    w = np.asarray(w, dtype=float).reshape(1, -1)
    banda = np.array([a["banda"] for a in activos], dtype=float).reshape(1, -1)
    if V.shape[1] != w.shape[1]:
        raise ValueError(f"dimensiones incompatibles: V {V.shape} vs w {w.shape}")

    total = V.sum(axis=1)

    if ap > 0.0:
        objetivo = (total + ap)[:, None] * w
        deficit = np.maximum(0.0, objetivo - V)
        suma_deficit = deficit.sum(axis=1, keepdims=True)
        con_deficit = suma_deficit > 0.0
        seguro = np.where(con_deficit, suma_deficit, 1.0)
        factor = np.where(con_deficit, np.minimum(1.0, ap / seguro), 0.0)
        compras = np.where(con_deficit, deficit * factor, ap * w)
        sobrante = ap - compras.sum(axis=1, keepdims=True)
        compras = compras + np.maximum(sobrante, 0.0) * w
        V = V + compras
    else:
        compras = np.zeros_like(V)

    total = V.sum(axis=1)
    peso = V / np.maximum(total, 1e-12)[:, None]
    desvio = peso - w

    delta = w * total[:, None] - V              # >0 falta, <0 sobra
    a_vender = np.where(desvio > banda, -delta, 0.0)
    a_comprar = np.where(desvio < -banda, delta, 0.0)

    total_vender = a_vender.sum(axis=1, keepdims=True)
    total_comprar = a_comprar.sum(axis=1, keepdims=True)
    movido = np.minimum(total_vender, total_comprar)

    ratio_v = np.where(total_vender > 0.0, movido / np.where(total_vender > 0.0, total_vender, 1.0), 0.0)
    ratio_c = np.where(total_comprar > 0.0, movido / np.where(total_comprar > 0.0, total_comprar, 1.0), 0.0)

    traspasos = a_comprar * ratio_c * (1.0 - coste) - a_vender * ratio_v
    V = V + traspasos

    if np.any(V < -1e-9):
        raise ValueError("saldo negativo tras el rebalanceo: revisa bandas y coste")
    return np.maximum(V, 0.0), compras, traspasos


def _meta(activos, esc):
    """Precalcula gastos, duraciones y máscaras de tipos para un escenario."""
    n_rf = len([a for a in activos if a["modo"] == "tipos"])
    col_tipos = {}
    k = 0
    for i, a in enumerate(activos):
        if a["modo"] == "tipos":
            col_tipos[i] = k
            k += 1
    return dict(
        n=len(activos),
        gastos=np.array([gasto_anual(a) for a in activos]),
        duracion=np.array([a.get("duracion", 0.0) for a in activos]),
        convexidad=np.array([a.get("convexidad", 0.0) for a in activos]),
        es_tipos=np.array([a["modo"] == "tipos" for a in activos]),
        es_fijo=np.array([a["modo"] == "fijo" for a in activos]),
        tasa=np.array([a.get("tasa", 0.0) for a in activos]),
        col_tipos=col_tipos,
        n_rf=n_rf,
    )


def retornos_periodo(m, esc, t):
    """Matriz (n_sims, N) de retornos netos de gastos para el periodo t."""
    S, N = esc["rp"].shape[0], m["n"]
    r = np.empty((S, N))
    r[:] = np.nan
    r[:, ~m["es_tipos"]] = esc["rp"][:, t, ~m["es_tipos"]]
    r[:, m["es_fijo"]] = m["tasa"][m["es_fijo"]] * FACTOR_TIEMPO
    for i, k in m["col_tipos"].items():
        yt = esc["yt"][:, t, k]
        yn = esc["yn"][:, t, k]
        dy = yn - yt
        r[:, i] = (yt * FACTOR_TIEMPO - m["duracion"][i] * dy
                   + 0.5 * m["convexidad"][i] * dy ** 2)
    return r - m["gastos"] * FACTOR_TIEMPO


def _recorrer(w, esc, activos, aportaciones, V0=None, coste=COSTE_TRASPASO,
              hitos=(), guardar=False):
    """Bucle único de simulación. Devuelve (total final, traza, totales en hitos)."""
    m = _meta(activos, esc)
    S = esc["rp"].shape[0]
    T = esc["rp"].shape[1]
    V0v = (np.full(m["n"], V_INICIAL / m["n"]) if V0 is None
           else np.asarray(V0, dtype=float).reshape(-1))
    if V0v.size != m["n"]:
        raise ValueError(f"V0 tiene {V0v.size} valores para {m['n']} activos")
    V = np.tile(V0v, (S, 1))
    pedidos = set(hitos)
    traza = [] if guardar else None
    totales = {}
    for t in range(T):
        if guardar:
            V, compras, traspasos = gestionar_periodo(V, w, aportaciones[t], activos, coste)
            traza.append((compras.copy(), traspasos.copy()))
        else:
            V, _, _ = gestionar_periodo(V, w, aportaciones[t], activos, coste)
        r = retornos_periodo(m, esc, t)
        if np.any(1.0 + r <= 0.0):
            raise ValueError("retorno imposible: revisa duración y escala de tipos")
        V = V * (1.0 + r)
        if (t + 1) in pedidos:
            totales[t + 1] = V.sum(axis=1).copy()
    final = V.sum(axis=1)
    return final, traza, totales


def simular(w, esc, activos, aportaciones, V0=None, coste=COSTE_TRASPASO,
            guardar=False):
    """Trayectoria de una cartera para todos los escenarios a la vez."""
    final, traza, _ = _recorrer(w, esc, activos, aportaciones, V0, coste, guardar=guardar)
    return (final, traza) if guardar else final


def simular_hitos(w, esc, activos, aportaciones, V0=None, hitos=(36,),
                  coste=COSTE_TRASPASO):
    """Valor total de la cartera en los periodos intermedios indicados."""
    return _recorrer(w, esc, activos, aportaciones, V0, coste, hitos=hitos)[0::2]


def estadisticos(V_final):
    """Media, percentiles, mínimo y CVaR 5% de un vector de valores finales."""
    n = len(V_final)
    k5 = max(1, int(round(0.05 * n)))
    ordenado = np.sort(V_final)
    return dict(
        E=float(V_final.mean()),
        P10=float(np.percentile(V_final, 10)),
        P50=float(np.percentile(V_final, 50)),
        P90=float(np.percentile(V_final, 90)),
        Min=float(V_final.min()),
        CVaR5=float(ordenado[:k5].mean()),
    )


def aportaciones_por_periodo(horizonte=HORIZONTE):
    """Vector de aportaciones por periodo: del CSV mensual o del plan anual."""
    ap = np.zeros(horizonte)
    if APORTACIONES_CSV is not None:
        for i, importe in APORTACIONES_CSV.items():
            if 0 <= i < horizonte:
                ap[i] = importe
        return ap
    por_anio = N_PERIODOS_BLOQUE if PERIODO == "M" else 1
    for anio, importe in PLAN_ANUAL.items():
        for k in range(por_anio):
            i = anio * por_anio + k
            if i < horizonte:
                ap[i] = importe / por_anio
    return ap


def comprometido_en(periodos):
    """Capital que el inversor ha puesto en el periodo indicado."""
    periodos = max(int(periodos), 1)
    return V_INICIAL + float(aportaciones_por_periodo(periodos)[:periodos].sum())


# ============================================================
# 6. OPTIMIZACIÓN SOBRE EL SÍMPLEX
# ============================================================
LIMITES_CLASE = {"RV": (0.0, 1.0), "RF": (0.0, 1.0)}   # p. ej. RV: (0.50, 0.90)


def _limites(activos):
    """
    Cotas por activo. Los límites de clase son sobre el TOTAL de la clase:
    un tope del 90% en RV significa que ningún activo de RV puede pasar del
    90% (una sola clase puede copar la cartera), no un 90%/nº_activos.
    El mínimo de clase se reparte a partes iguales, que es condición suficiente.
    """
    mins = np.array([a["w_min"] for a in activos], dtype=float)
    maxs = np.array([a["w_max"] for a in activos], dtype=float)
    for clase, (lo, hi) in LIMITES_CLASE.items():
        filas = np.array([a["clase"] == clase for a in activos])
        if filas.any():
            if lo > 0.0:
                mins[filas] = np.maximum(mins[filas], lo / filas.sum())
            if hi < 1.0:
                maxs[filas] = np.minimum(maxs[filas], hi)
    return mins, maxs


def reparar(w, mins, maxs, iteraciones=200):
    """Proyecta un vector de pesos al símplex respetando cotas por activo."""
    w = np.clip(np.asarray(w, dtype=float), mins, maxs)
    for _ in range(iteraciones):
        s = w.sum()
        if abs(s - 1.0) <= 1e-12:
            return w
        hueco = 1.0 - s
        if hueco > 0:
            cap = np.maximum(maxs - w, 0.0)
        else:
            cap = np.maximum(w - mins, 0.0)
        if cap.sum() <= 1e-15:
            return None
        w = w + cap * (hueco / cap.sum())
        w = np.clip(w, mins, maxs)
    return w if abs(w.sum() - 1.0) <= 1e-9 else None


def muestrear_pesos(activos, n, rng, centro=None, concentracion=1.0):
    """Genera carteras candidatas: símplex aleatorio y esquinas (todo en un activo)."""
    mins, maxs = _limites(activos)
    N = len(activos)
    salida, intentos = [], 0
    while len(salida) < n and intentos < 200:
        intentos += 1
        lote = max(n, 50)
        if centro is None:
            crudo = rng.dirichlet(np.ones(N) * concentracion, size=lote)
        else:
            crudo = centro + rng.normal(0.0, concentracion, size=(lote, N))
        for c in crudo:
            r = reparar(c, mins, maxs)
            if r is not None:
                salida.append(r)
                if len(salida) >= n:
                    break
    if not salida:
        raise ValueError("no se pudo muestrear ninguna cartera factible")
    return np.array(salida[:n])


def evaluar(pesos, esc, activos, ap, V0=None, hitos=None):
    """Matriz (n_carteras, n_sims) de valores finales y, si se piden, de los hitos."""
    finales, en_hito = [], []
    for w in pesos:
        if hitos:
            f, tot = simular_hitos(w, esc, activos, ap, V0, hitos=hitos)
            en_hito.append(tot[hitos[0]])
        else:
            f = simular(w, esc, activos, ap, V0)
        finales.append(f)
    return np.vstack(finales), (np.vstack(en_hito) if hitos else None)


def _factible(est, suelo_p10, suelo_cola, p_gar):
    """True si la cartera cumple garantía y suelos con el margen exigido."""
    return (est["P10"] >= suelo_p10 and est["CVaR5"] >= suelo_cola
            and p_gar >= PROB_GARANTIA)


def optimizar(activos, ap, V0, retornos, tipos, rng, verbose=True, pesos_fijos=None):
    """
    Dos etapas: exploración con pocas simulaciones y muchas carteras, y
    recálculo de los finalistas con las simulaciones completas.
    """
    suelo_p10 = P10_FLOOR_FRAC * TOTAL_COMPROMETIDO
    suelo_cola = TAIL_FLOOR_FRAC * TOTAL_COMPROMETIDO
    comp_gar = comprometido_en(HORIZONTE_GARANTIA)
    hitos = [HORIZONTE_GARANTIA]

    esc_exp = bootstrap(retornos, tipos, HORIZONTE, N_SIMS_EXPLORACION, seed=1)
    pesos = muestrear_pesos(activos, N_CARTERAS_EXPLORACION, rng)
    esquinas = []
    for i in range(len(activos)):
        e = np.zeros(len(activos))
        e[i] = 1.0
        r = reparar(e, *_limites(activos))
        if r is not None:
            esquinas.append(r)
    if esquinas:
        pesos = np.vstack([pesos, np.array(esquinas)])
    V_exp, H_exp = evaluar(pesos, esc_exp, activos, ap, V0, hitos=hitos)
    p_exp = (H_exp >= comp_gar).mean(axis=1)
    est_exp = [estadisticos(v) for v in V_exp]
    E_exp = np.array([e["E"] for e in est_exp])
    fact_exp = np.array([_factible(e, suelo_p10, suelo_cola, p)
                         for e, p in zip(est_exp, p_exp)])

    if verbose:
        print(f"  exploración: {len(pesos)} carteras × {N_SIMS_EXPLORACION:,} escenarios "
              f"({int(fact_exp.sum())} cumplen las tres restricciones, "
              f"{int((p_exp >= PROB_GARANTIA).sum())} solo la garantía)")

    # Finalistas: borde agresivo, cartera central, la que más cumple la garantía
    # y las mejores por E[V]
    orden = np.argsort(-E_exp)
    elegidos = list(orden[:N_FINALISTAS])
    elegidos.insert(0, int(np.argmax(p_exp)))
    if fact_exp.any():
        borde = int(np.where(fact_exp)[0][np.argmax(E_exp[fact_exp])])
        elegidos.insert(0, borde)
        central = pesos[fact_exp].mean(axis=0)
        central = reparar(central, *_limites(activos))
        if central is not None:
            pesos = np.vstack([pesos, central])
            elegidos.append(len(pesos) - 1)
    elegidos = list(dict.fromkeys(elegidos))
    finalistas = pesos[elegidos]
    if pesos_fijos is not None:
        # El usuario ya ha decidido: se evalúa su cartera y nada más.
        finalistas = np.asarray(pesos_fijos, dtype=float).reshape(1, -1)

    esc_fin = bootstrap(retornos, tipos, HORIZONTE, N_SIMS_FINAL, seed=2)
    V_fin, H_fin = evaluar(finalistas, esc_fin, activos, ap, V0, hitos=hitos)
    p_fin = (H_fin >= comp_gar).mean(axis=1)
    est_fin = [estadisticos(v) for v in V_fin]
    fact_fin = np.array([_factible(e, suelo_p10, suelo_cola, p)
                         for e, p in zip(est_fin, p_fin)])

    if fact_fin.any():
        idx = np.where(fact_fin)[0]
        holgados = [i for i in idx if p_fin[i] >= PROB_GARANTIA + MARGEN_GARANTIA]
        cand = holgados if holgados else list(idx)
        i_opt = int(cand[int(np.argmax([est_fin[i]["E"] for i in cand]))])
    else:
        # Restricción infeasible: se maximiza el cumplimiento, no la rentabilidad
        i_opt = int(np.argmax(p_fin))

    return dict(pesos=finalistas, est=est_fin, fact=fact_fin, i_opt=i_opt,
                V=V_fin, esc_fin=esc_fin, suelo_p10=suelo_p10,
                suelo_cola=suelo_cola, esc_exp=esc_exp, E_exp=E_exp,
                pesos_exp=pesos[:N_CARTERAS_EXPLORACION], est_exp=est_exp,
                fact_exp=fact_exp, p_gar=p_fin, comp_gar=comp_gar)


def regret_por_regimen(finalistas, activos, ap, V0, retornos, tipos,
                       periodos, verbose=True):
    """Minimax regret de cada finalista sobre varios regímenes históricos."""
    E_reg = []
    for nombre, ini, fin in periodos:
        mask = (retornos.index >= ini) & (retornos.index <= fin)
        sub = retornos[mask]
        sub_t = tipos[mask]
        nb = bloques_disjuntos(len(sub))
        if len(sub) < VENTANA_COMUN_MINIMA:
            if verbose:
                print(f"  {nombre}: datos insuficientes ({len(sub)} sesiones), se omite")
            continue
        esc = bootstrap(sub, sub_t, HORIZONTE, max(500, N_SIMS_EXPLORACION // 2), seed=7)
        E = np.array([simular(w, esc, activos, ap, V0).mean() for w in finalistas])
        E_reg.append((nombre, E, nb))
        if verbose:
            aviso = "  ⚠️ pocos bloques independientes" if nb < 10 else ""
            print(f"  {nombre}: {len(sub)} sesiones, {nb} bloques{aviso}")
    if len(E_reg) < 2:
        return None
    matriz = np.vstack([e for _, e, _ in E_reg])          # (regímenes, finalistas)
    mejor_ex_post = matriz.max(axis=1, keepdims=True)
    regret = (mejor_ex_post - matriz).max(axis=0)          # (finalistas,)
    return dict(regret=regret, por_regimen=matriz,
                nombres=[n for n, _, _ in E_reg], bloques=[b for _, _, b in E_reg])


# ============================================================
# 7. POLÍTICA Y ESTADO (persistencia)
# ============================================================
def hash_parametros(activos):
    """Huella de los parámetros: si cambia, la política guardada caduca."""
    payload = dict(
        activos=[{k: a[k] for k in ("id", "modo", "ticker", "fx", "clase", "w_min", "w_max")}
                 for a in activos],
        periodo=PERIODO, horizonte=HORIZONTE,
        suelos=[P10_FLOOR_FRAC, TAIL_FLOOR_FRAC],
        garantia=[HORIZONTE_GARANTIA, PROB_GARANTIA],
        limites=LIMITES_CLASE, ini=FECHA_INI, fin=FECHA_FIN,
    )
    blob = json.dumps(payload, sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def cargar_json(ruta):
    """Lee un JSON y devuelve None si el fichero no existe."""
    if not os.path.exists(ruta):
        return None
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def guardar_json(ruta, obj):
    """Escribe un JSON con acentos legibles e indentado."""
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ruta)


def politica_vigente(politica, activos, forzar=False):
    """Decide si la política guardada sirve o hay que recalcular."""
    if forzar or politica is None:
        return False, "sin política previa" if politica is None else "forzado"
    if politica.get("hash_parametros") != hash_parametros(activos):
        return False, "han cambiado los parámetros de cálculo"
    try:
        edad = (date.today() - date.fromisoformat(politica["fecha_calculo"])).days / 30.44
    except Exception:
        return False, "fecha de cálculo ilegible"
    if edad > FREC_POLITICA_MESES:
        return False, f"política caducada ({edad:.1f} meses > {FREC_POLITICA_MESES})"
    return True, f"política vigente de {politica['fecha_calculo']} ({edad:.1f} meses)"


def escribir_politica(pesos_dict, activos, est, datos, garantia=None):
    """Guarda politica.json con pesos, garantía, datos y fecha de caducidad."""
    politica = dict(
        fecha_calculo=date.today().isoformat(),
        periodo=PERIODO,
        horizonte_periodos=HORIZONTE,
        hash_parametros=hash_parametros(activos),
        cadencia_meses=FREC_POLITICA_MESES,
        pesos=pesos_dict,
        bandas={a["id"]: a["banda"] for a in activos},
        limites={a["id"]: [a["w_min"], a["w_max"]] for a in activos},
        suelos=dict(p10_frac=P10_FLOOR_FRAC, cola_frac=TAIL_FLOOR_FRAC,
                    p10_eur=P10_FLOOR_FRAC * TOTAL_COMPROMETIDO,
                    cola_eur=TAIL_FLOOR_FRAC * TOTAL_COMPROMETIDO),
        estadisticos=est,
        garantia=garantia,
        datos=datos,
    )
    guardar_json(RUTA_POLITICA, politica)
    return politica


def cargar_politica(activos, requerida=True):
    """Lee la política guardada; si no existe, pide ejecutar planificar."""
    pol = cargar_json(RUTA_POLITICA)
    if pol is None:
        if requerida:
            raise SystemExit(
                "No existe politica.json. Ejecuta primero:\n"
                "    python cartera.py --modo planificar"
            )
        return None
    ids_pol = set(pol.get("pesos", {}))
    ids_act = set(ids(activos))
    if ids_pol != ids_act:
        raise SystemExit(
            f"politica.json no casa con el registro de activos.\n"
            f"  en política: {sorted(ids_pol)}\n  en registro: {sorted(ids_act)}"
        )
    suma = sum(pol["pesos"].values())
    if abs(suma - 1.0) > 1e-6:
        raise SystemExit(f"los pesos de politica.json suman {suma:.6f}, no 1")
    return pol


def cargar_estado(activos, requerida=True):
    """Lee salida/estado.json: tus posiciones reales de cada fondo."""
    est = cargar_json(RUTA_ESTADO)
    if est is None:
        if requerida:
            raise SystemExit(
                "No existe estado.json con la cartera real.\n"
                "Créalo a partir de la política con:\n"
                "    python cartera.py --modo rebalanceo --init-estado\n"
                "o edítalo a mano: {fecha, aportacion_mes, fondos: {ID: {participaciones, vl}}}"
            )
        return None
    faltan = set(ids(activos)) - set(est.get("fondos", {}))
    sobran = set(est.get("fondos", {})) - set(ids(activos))
    if faltan:
        raise SystemExit(f"estado.json no tiene posición para: {sorted(faltan)}")
    if sobran:
        print(f"⚠️  estado.json tiene fondos fuera de la política: {sorted(sobran)}")
    return est


def valor_estado(estado, activos):
    """Vector de valores por fondo (participaciones × VL)."""
    V = []
    for a in activos:
        f = estado["fondos"][a["id"]]
        if "valor" in f and f["valor"] is not None:
            V.append(float(f["valor"]))
        else:
            V.append(float(f.get("participaciones", 0.0)) * float(f.get("vl", 0.0)))
    return np.array(V)


# ============================================================
# 8. INFORMES
# ============================================================
def pesos_objetivo(politica, activos):
    """Traduce la política a un vector de pesos en el orden del registro."""
    return np.array([politica["pesos"][a["id"]] for a in activos], dtype=float)


def _renormalizar(w, mascara):
    """Deja solo los activos de la máscara, repartiendo su peso hasta 1."""
    w = np.asarray(w, dtype=float)
    sub = w * mascara
    total = sub.sum()
    return sub / total if total > 1e-9 else None


def _mezcla_clase(w, mascara, objetivo):
    """Cartera con `objetivo` de peso en la máscara, proporcional a los pesos."""
    dentro = _renormalizar(w, mascara)
    fuera = _renormalizar(w, ~mascara)
    if dentro is None or fuera is None:
        return None
    return dentro * objetivo + fuera * (1.0 - objetivo)


def tabla_deriva(activos, V, w_obj, ap):
    """Compara el peso actual con el objetivo y marca quién se sale de banda."""
    total = V.sum() + ap
    peso = V / max(V.sum(), 1e-12)
    filas = []
    for i, a in enumerate(activos):
        desvio_pp = (peso[i] - w_obj[i]) * 100.0
        # 1e-9: 0,75 - 0,70 no debe disparar la banda por error de coma flotante
        desvio = abs(peso[i] - w_obj[i])
        if desvio > a["banda"] + 1e-9:
            estado = "REBALANCEAR"
        elif desvio > a["banda"] - 5e-4:
            estado = "LÍMITE"
        else:
            estado = "OK"
        filas.append(dict(fondo=a["id"], valor=V[i], peso=peso[i],
                          objetivo=w_obj[i], desvio_pp=desvio_pp,
                          banda=a["banda"] * 100.0,
                          estado=estado))
    return dict(filas=filas, total=total)


def imprimir_deriva(tab, ap):
    """Muestra la tabla de deriva con el desvío en puntos porcentuales."""
    print("\n" + "=" * 84)
    print("TABLA DE DERIVA")
    print("=" * 84)
    print(f"{'fondo':<12}{'valor':>12}{'peso':>9}{'objetivo':>10}"
          f"{'desvío':>10}{'banda':>8}  estado")
    for f in tab["filas"]:
        print(f"{f['fondo']:<12}{f['valor']:>12,.2f}{f['peso']*100:>8.1f}%"
              f"{f['objetivo']*100:>9.1f}%{f['desvio_pp']:>+9.1f}pp"
              f"{f['banda']:>7.0f}%  {f['estado']}")
    print(f"{'TOTAL':<12}{tab['total']:>12,.2f}   (aportación del mes: {ap:,.2f} €)")


def calcular_ordenes(activos, estado_valor, w_obj, ap, coste=COSTE_TRASPASO):
    """Órdenes de compra sin ventas: reparte la aportación por déficit."""
    V_post, compras, traspasos = gestionar_periodo(
        estado_valor.reshape(1, -1), w_obj, ap, activos, coste
    )
    ordenes = []
    for i, a in enumerate(activos):
        c = float(compras[0, i])
        t = float(traspasos[0, i])
        if c > 0.01:
            ordenes.append(dict(fondo=a["id"], operacion="APORTAR", importe=c))
        if t > 0.01:
            ordenes.append(dict(fondo=a["id"], operacion="TRASPASAR_A", importe=t))
        elif t < -0.01:
            ordenes.append(dict(fondo=a["id"], operacion="TRASPASAR_DESDE", importe=-t))
    return ordenes, float(compras.sum()), float(np.abs(traspasos).sum() / 2.0)


def imprimir_ordenes(ordenes, movido, coste, vls):
    """Lista las órdenes del mes con importe, participaciones y VL."""
    if not ordenes:
        print("\n>>> SIN ACCIÓN: no hay aportación ni desviaciones fuera de banda.")
        return
    print("\n" + "=" * 84)
    print("ÓRDENES DEL MES")
    print("=" * 84)
    print(f"{'fondo':<12}{'operación':<18}{'importe':>12}{'part. est.':>12}{'VL':>10}")
    for o in ordenes:
        vl = vls.get(o["fondo"])
        part = f"{o['importe']/vl:>12,.4f}" if vl else f"{'—':>12}"
        vl_txt = f"{vl:>10,.4f}" if vl else f"{'—':>10}"
        print(f"{o['fondo']:<12}{o['operacion']:<18}{o['importe']:>12,.2f}{part}{vl_txt}")
    print(f"\n  órdenes: {len(ordenes)}  |  traspasado: {movido:,.2f} €  "
          f"|  coste estimado: {movido*coste:,.2f} €")
    print(f"  liquidación: T+{DIAS_LIQUIDACION} (la aportación de este mes entra con VL posterior)")
    print("  traspaso entre fondos en España: no tributa")


def tabla_instrucciones(w, esc, activos, ap, V0, i_escenario):
    """Reproduce el escenario mediano y devuelve la tabla de instrucciones."""
    esc1 = {k: (v[i_escenario:i_escenario + 1] if hasattr(v, "shape") else v)
            for k, v in esc.items()}
    final, traza = simular(w, esc1, activos, ap, V0, guardar=True)
    filas = []
    for t, (compras, traspasos) in enumerate(traza):
        fila = {"Periodo": t, "Aportación": ap[t]}
        for i, a in enumerate(activos):
            fila[f"Comprar_{a['id']}"] = float(compras[0, i])
            fila[f"Trasp_{a['id']}"] = float(traspasos[0, i])
        filas.append(fila)
    return filas, float(final[0])


def imprimir_instrucciones(filas, activos, final_mediano):
    """Instrucciones de compra de un escenario concreto."""
    print("\n" + "=" * 100)
    print(f"INSTRUCCIONES POR PERIODO (escenario mediano)  —  capital final {final_mediano:,.2f} €")
    print("=" * 100)
    cab = f"{'Per':>4}{'Aport.':>10}" + "".join(f"{a['id'][:9]:>11}" for a in activos)
    print(cab + "   (compras > 0; traspasos con signo)")
    for f in filas:
        linea = f"{f['Periodo']:>4}{f['Aportación']:>10,.0f}"
        for a in activos:
            compra = f["Comprar_" + a["id"]]
            trasp = f["Trasp_" + a["id"]]
            importe = compra + trasp
            linea += f"{importe:>11,.0f}" if abs(importe) > 0.5 else f"{'·':>11}"
        print(linea)


def graficar_carteras(resultado, activos, ruta):
    """Dispersión de las carteras exploradas (E[V] frente a P10)."""
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    fig, ax = plt.subplots(figsize=(11, 6), dpi=120)
    est = resultado["est_exp"]
    E = np.array([e["E"] for e in est])
    C = np.array([e["CVaR5"] for e in est])
    f = resultado["fact_exp"]
    ax.scatter(C[~f], E[~f], s=8, alpha=0.25, color="#a0aec0", label="no factible")
    ax.scatter(C[f], E[f], s=12, alpha=0.75, color="#2f855a", label="factible")
    i = resultado["i_opt"]
    ax.scatter([resultado["est"][i]["CVaR5"]], [resultado["est"][i]["E"]], s=160,
               marker="*", color="#c53030", label="cartera elegida", zorder=5)
    ax.axvline(resultado["suelo_cola"], color="#9b2c2c", ls="--", lw=1.2,
               label=f"suelo CVaR 5% ({resultado['suelo_cola']:,.0f} €)")
    ax.axhline(resultado["suelo_p10"], color="#dd6b20", ls="--", lw=1.2,
               label=f"suelo P10 ({resultado['suelo_p10']:,.0f} €)")
    ax.set_xlabel("CVaR 5% (€)")
    ax.set_ylabel("E[V] (€)")
    ax.set_title("Carteras evaluadas: riesgo de cola frente a valor esperado")
    ax.yaxis.set_major_formatter(mtick.StrMethodFormatter("{x:,.0f}"))
    ax.xaxis.set_major_formatter(mtick.StrMethodFormatter("{x:,.0f}"))
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(ruta)
    plt.close(fig)
    return ruta


def graficar_pesos(w, activos, ruta, titulo="Pesos objetivo por fondo"):
    """Barras con el peso de cada fondo en la cartera elegida."""
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 0.6 * len(activos) + 2), dpi=120)
    y = np.arange(len(activos))
    ax.barh(y, w * 100, color="#2b6cb0", alpha=0.85)
    for i, a in enumerate(activos):
        ax.plot([a["w_min"] * 100, a["w_max"] * 100], [i, i], color="#c53030",
                lw=2, alpha=0.7)
        ax.text(w[i] * 100 + 0.5, i, f"{w[i]*100:.1f}%", va="center", fontsize=9)
    ax.set_yticks(y)
    ax.set_yticklabels([a["id"] for a in activos])
    ax.set_xlabel("peso (%)  —  línea roja: w_min / w_max")
    ax.set_title(titulo)
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(ruta)
    plt.close(fig)
    return ruta


def graficar_deriva(tab, ruta):
    """Barras de desvío actual frente al objetivo, con la banda marcada."""
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    filas = tab["filas"]
    fig, ax = plt.subplots(figsize=(9, 0.6 * len(filas) + 2), dpi=120)
    y = np.arange(len(filas))
    desv = np.array([f["desvio_pp"] for f in filas])
    color = {"REBALANCEAR": "#c53030", "LÍMITE": "#b7791f"}
    colores = [color.get(f["estado"], "#2f855a") for f in filas]
    ax.barh(y, desv, color=colores, alpha=0.85)
    for i, f in enumerate(filas):
        ax.plot([-f["banda"], f["banda"]], [i, i], color="#1a202c", lw=1.6, alpha=0.8)
    ax.axvline(0, color="#1a202c", lw=1)
    ax.set_yticks(y)
    ax.set_yticklabels([f["fondo"] for f in filas])
    ax.set_xlabel("desviación vs objetivo (pp)  —  línea negra: banda")
    ax.set_title("Deriva actual frente a banda")
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(ruta)
    plt.close(fig)
    return ruta


# ============================================================
# 9. HISTORIAL E IDEMPOTENCIA
# ============================================================
COLUMNAS_HIST = ["fecha_revision", "politica_fecha", "pesos_antes",
                 "n_ordenes", "importe_movido", "estado"]


def leer_historial():
    """Lee salida/historial.csv como lista de diccionarios."""
    if not os.path.exists(RUTA_HISTORIAL):
        return pd.DataFrame(columns=COLUMNAS_HIST)
    return pd.read_csv(RUTA_HISTORIAL)


def mes_actual():
    """Mes en formato AAAA-MM, que es la clave del historial."""
    return date.today().strftime("%Y-%m")


def anotar_historial(pol, pesos, ordenes, movido, forzar=False, activos=None):
    """Añade la revisión del mes al historial (una fila por mes)."""
    activos = activos if activos is not None else ACTIVOS
    hist = leer_historial()
    mes = mes_actual()
    pendiente = hist[(hist["fecha_revision"] == mes) & (hist["estado"] == "pendiente")]
    if not pendiente.empty and not forzar:
        print(f"\n⚠️  Ya hay órdenes 'pendiente' para {mes}. No se reemiten "
              f"(usa --forzar para duplicar, o --cerrar para marcarlas ejecutadas).")
        return False
    fila = dict(fecha_revision=mes, politica_fecha=pol["fecha_calculo"],
                pesos_antes=json.dumps({a["id"]: round(float(v), 6)
                                        for a, v in zip(activos, pesos)}),
                n_ordenes=len(ordenes), importe_movido=round(movido, 2),
                estado="pendiente")
    hist = pd.concat([hist, pd.DataFrame([fila])], ignore_index=True)
    hist.to_csv(RUTA_HISTORIAL, index=False)
    return True


def cerrar_mes():
    """Marca el mes pendiente como ejecutado tras operar en la plataforma."""
    hist = leer_historial()
    if hist.empty:
        print("historial vacío: no hay nada que cerrar")
        return
    ult = hist.index[-1]
    if hist.loc[ult, "estado"] != "pendiente":
        print("la última entrada del historial ya estaba cerrada")
        return
    hist.loc[ult, "estado"] = "ejecutado"
    hist.to_csv(RUTA_HISTORIAL, index=False)
    print(f"mes {hist.loc[ult, 'fecha_revision']} marcado como ejecutado")


# ============================================================
# 10. MODO PLANIFICAR
# ============================================================
PERIODOS_REGIMEN = [
    ("2009-2014", "2009-01-01", "2014-12-31"),
    ("2014-2019", "2014-01-01", "2019-12-31"),
    ("2019-2024", "2019-01-01", "2024-12-31"),
]


def _planificar_detallado(forzar=False, seed=42, graficos=True):
    """Cálculo completo con todo su volcado técnico; la salida la decide planificar()."""
    activos = cargar_registro()
    validar_registro(activos)

    print("=" * 84)
    print("PLANIFICACIÓN MULTI-ACTIVO")
    print("=" * 84)
    previa = cargar_json(RUTA_POLITICA)
    vigente, motivo = politica_vigente(previa, activos, forzar)
    print(f"  política: {motivo}")
    if vigente:
        print("  No se recalcula: los pesos no deben moverse por ruido de bootstrap.")
        print("  Usa --forzar para recalcular igualmente.")
        return dict(estado="vigente", motivo=motivo, politica=previa, activos=activos)

    retornos, tipos, avisos = descargar_activos(activos)
    for a in avisos:
        print(f"  ⚠️  {a}")
    print(f"  activos: {len(activos)}  |  sesiones comunes: {len(retornos)}  "
          f"({retornos.index[0].date()} → {retornos.index[-1].date()})")
    print(f"  bloques independientes de 1 año: {bloques_disjuntos(len(retornos))}")
    print(f"  periodo: {PERIODO} ({SESIONES_POR_PERIODO} sesiones)  |  "
          f"horizonte: {HORIZONTE} periodos  |  sims: {N_SIMS_FINAL:,}")

    ap = aportaciones_por_periodo()
    n = len(activos)
    V0 = np.full(n, V_INICIAL / n)
    rng = np.random.default_rng(seed)

    fijos = None
    if W_FIJOS:
        ids = [a["id"] for a in activos]
        desconocidos = [k for k in W_FIJOS if k not in ids]
        if desconocidos:
            raise SystemExit(f"parametros.json: pesos_fijos menciona ids que no "
                             f"están en activos.csv: {desconocidos}")
        fijos = np.array([float(W_FIJOS.get(k, 0.0)) for k in ids])
        if abs(fijos.sum() - 1.0) > 1e-6:
            raise SystemExit(f"parametros.json: pesos_fijos suma {fijos.sum():.4f}, "
                             f"debe sumar 1")
        print(f"  pesos fijados por ti: " +
              ", ".join(f"{k} {v*100:.0f}%" for k, v in W_FIJOS.items() if v))

    res = optimizar(activos, ap, V0, retornos, tipos, rng, pesos_fijos=fijos)
    suelo_p10, suelo_cola = res["suelo_p10"], res["suelo_cola"]

    print("\n" + "=" * 100)
    print("FINALISTAS  (recalculados con las simulaciones completas)")
    print("=" * 100)
    print(f"{'#':>3}{'E[V]':>11}{'P10':>10}{'CVaR5':>10}{'P50':>11}{'P90':>11}"
          f"{'RV':>6}{'P(sin pérdida)':>16}  factible")
    for i, e in enumerate(res["est"]):
        rv = sum(p for p, a in zip(res["pesos"][i], activos) if a["clase"] == "RV")
        marca = "OK" if res["fact"][i] else "--"
        print(f"{i:>3}{e['E']:>11,.0f}{e['P10']:>10,.0f}{e['CVaR5']:>10,.0f}"
              f"{e['P50']:>11,.0f}{e['P90']:>11,.0f}{rv*100:>5.0f}%"
              f"{res['p_gar'][i]*100:>15.1f}%  {marca}")

    print(f"\n  suelos: P10 >= {suelo_p10:,.0f} €  y  CVaR 5% >= {suelo_cola:,.0f} €")
    print(f"  garantía: P(V >= {res['comp_gar']:,.0f} € a {HORIZONTE_GARANTIA} periodos) "
          f">= {PROB_GARANTIA:.0%}")
    if not res["fact"].any() and fijos is not None:
        print(f"  AVISO: tu cartera da {float(res['p_gar'][0])*100:.1f}% de garantía "
              f"frente al {PROB_GARANTIA:.0%} que exiges.")
        print(f"         Pesos fijos: no se cambia la cartera, solo se te dice qué "
              f"estás aceptando.")
        print(f"         Para llegar al {PROB_GARANTIA:.0%}: baja renta variable o "
              f"alarga el horizonte de garantía.")
    elif not res["fact"].any():
        mejor = float(max(res["p_gar"]))
        print(f"  AVISO: ninguna cartera cumple las tres restricciones.")
        print(f"         El máximo alcanzable de la garantía es {mejor:.1%} "
              f"frente al {PROB_GARANTIA:.0%} exigido "
              f"({(mejor-PROB_GARANTIA)*100:+.1f} pp).")
        print(f"         Se elige la que MÁS cumple la garantía, no la de mayor E[V].")
        print(f"         Para que sea factible: alarga HORIZONTE_GARANTIA, baja "
              f"PROB_GARANTIA, o sube el peso de efectivo.")

    i_opt = res["i_opt"]
    w = res["pesos"][i_opt]
    est_opt = res["est"][i_opt]

    print("\n" + "=" * 84)
    print("CARTERA FIJADA POR TI (no optimizada)" if fijos is not None else
          "POLÍTICA ELEGIDA (máxima E[V] dentro de lo factible)")
    print("=" * 84)
    for a, p in zip(activos, w):
        print(f"  {a['id']:<12}{a['nombre']:<22}{p*100:>6.1f}%   "
              f"banda ±{a['banda']*100:.0f}%   gasto {gasto_anual(a)*100:.3f}%/año")
    rv = sum(p for p, a in zip(w, activos) if a["clase"] == "RV")
    print(f"  {'RV total':<12}{'':<22}{rv*100:>6.1f}%   RF total {100-rv*100:.1f}%")

    print("\n  Probabilidad de no perder el capital comprometido, por horizonte:")
    hitos = sorted({h for h in (12, 24, 36, 60, HORIZONTE) if h <= HORIZONTE})
    _, totales = simular_hitos(w, res["esc_fin"], activos, ap, V0, hitos=hitos)
    for h in hitos:
        comp = comprometido_en(h)
        p = float((totales[h] >= comp).mean())
        marca = "   <- restricción exigida" if h == HORIZONTE_GARANTIA else ""
        print(f"    {h:>3} periodos ({h/12:>4.1f} años)   P(no perder) {p*100:>5.1f}%"
              f"   sobre {comp:,.0f} €{marca}")

    # Lo que cuesta la garantía: la alternativa agresiva y la de no arriesgar nada
    rv_mask = np.array([a["clase"] == "RV" for a in activos])
    rf_mask = ~rv_mask
    comparaciones = []
    opciones = [("60% en bolsa", _mezcla_clase(w, rv_mask, 0.60))]
    fijos = [i for i, a in enumerate(activos) if a["modo"] == "fijo"]
    if fijos:
        w_caja = np.zeros(len(activos))
        w_caja[fijos[0]] = 1.0
        opciones.append(("todo en efectivo", w_caja))
    for etiqueta, w_ref in opciones:
        if w_ref is None:
            continue
        f_ref, tot_ref = simular_hitos(w_ref, res["esc_fin"], activos, ap, V0,
                                       hitos=[HORIZONTE_GARANTIA])
        comparaciones.append(dict(
            etiqueta=etiqueta, E=float(np.mean(f_ref)),
            p=float((tot_ref[HORIZONTE_GARANTIA] >= res["comp_gar"]).mean())))

    print("\n  Referencias para juzgar si los suelos:")
    for etiqueta, w_ref in (
        ("100% RF", _renormalizar(w, rf_mask)),
        ("60/40 (60% RV)", _mezcla_clase(w, rv_mask, 0.60)),
        ("100% RV", _renormalizar(w, rv_mask)),
    ):
        if w_ref is None:
            continue
        e = estadisticos(simular(w_ref, res["esc_fin"], activos, ap, V0))
        print(f"    {etiqueta:<16} E={e['E']:>9,.0f}  P10={e['P10']:>9,.0f}  "
              f"CVaR5={e['CVaR5']:>9,.0f}")
    n_fact = int(res["fact"].sum())
    if n_fact == len(res["fact"]):
        print("  AVISO: todos los finalistas son factibles; los suelos no están filtrando.")
        print("         Súbelos (P10_FLOOR_FRAC / TAIL_FLOOR_FRAC) o léelos como cota,")
        print("         no como restricción: la elección es solo máxima E[V].")

    regret = regret_por_regimen(res["pesos"], activos, ap, V0, retornos, tipos,
                                PERIODOS_REGIMEN)
    if regret is None:
        print(f"\n  Análisis por regímenes omitido: con horizonte de {HORIZONTE/12:.0f} años")
        print("  no quedan sub-ventanas históricas con bloques suficientes.")
    if regret is not None:
        print("\n  Minimax regret entre regímenes (criterio de robustez):")
        for i, r in enumerate(regret["regret"]):
            if res["fact"][i]:
                print(f"    #{i}  regret máximo {r:>10,.0f} €  "
                      f"(E[V] {res['est'][i]['E']:,.0f} €)")
        elegibles = [i for i in range(len(res["pesos"])) if res["fact"][i]]
        if elegibles:
            i_rob = min(elegibles, key=lambda i: regret["regret"][i])
            print(f"    cartera con menor regret: #{i_rob} "
                  f"({'es la elegida' if i_rob == i_opt else 'alternativa más robusta'})")

    datos = dict(desde=str(retornos.index[0].date()), hasta=str(retornos.index[-1].date()),
                 sesiones=len(retornos), bloques=bloques_disjuntos(len(retornos)),
                 n_sims=N_SIMS_FINAL, semilla=seed)
    pol = escribir_politica(
        {a["id"]: float(p) for a, p in zip(activos, w)}, activos, est_opt, datos,
        garantia=dict(horizonte_periodos=HORIZONTE_GARANTIA,
                      probabilidad=PROB_GARANTIA,
                      capital_comprometido=res["comp_gar"],
                      cumplimiento=float(res["p_gar"][i_opt])))
    print(f"\n  politica.json escrito: {RUTA_POLITICA}")

    final_all = res["V"][i_opt]
    i_med = int(np.argmin(np.abs(final_all - np.median(final_all))))
    filas, final_med = tabla_instrucciones(w, res["esc_fin"], activos, ap, V0, i_med)
    imprimir_instrucciones(filas, activos, final_med)

    if graficos:
        for r in (graficar_carteras(res, activos, os.path.join(DIR_GRAFICOS, "carteras.png")),
                  graficar_pesos(w, activos, os.path.join(DIR_GRAFICOS, "pesos.png"))):
            print(f"  gráfico: {r}")
    return dict(estado="calculado", motivo=motivo, politica=pol, activos=activos,
                w=w, est_opt=est_opt, res=res, ap=ap, V0=V0, hitos=hitos,
                totales=totales, comparaciones=comparaciones, datos=datos,
                retornos=retornos, tipos=tipos, avisos=avisos,
                fijos=fijos is not None)



# ============================================================
# 10b. PRESENTACIÓN: RESUMEN E INFORME
# ============================================================
ANCHO = 78


def _num(x, dec=0):
    """Formato español: 18.300 y 92,9."""
    return f"{x:,.{dec}f}".replace(",", "@").replace(".", ",").replace("@", ".")


def resumen_ejecutivo(d):
    """Lo que hay que leer: decisión, garantía y qué cuesta. Sin jerga."""
    activos, w, res = d["activos"], d["w"], d["res"]
    i_opt = res["i_opt"]
    comp = res["comp_gar"]
    p_gar = float(res["p_gar"][i_opt])
    p_largo = float((d["totales"][HORIZONTE] >= comprometido_en(HORIZONTE)).mean())
    p10 = float(np.percentile(d["totales"][HORIZONTE_GARANTIA], 10))
    rv = float(sum(p for p, a in zip(w, activos) if a["clase"] == "RV"))

    aportado = comp - V_INICIAL
    L = ["=" * ANCHO,
         f"DECISIÓN — {_num(comp)} € comprometidos "
         f"({_num(V_INICIAL)} de inicio + {_num(aportado)} en aportaciones)",
         "=" * ANCHO]
    for i in np.argsort(-w):
        if w[i] < 0.0005:
            continue
        L.append(f"  {_num(comp * w[i]):>9} €   {_num(w[i]*100, 1):>5}%   "
                 f"{activos[i]['nombre']}")
    L.append("")
    L.append(f"  Renta variable {_num(rv*100, 1)}%   |   renta fija y efectivo {_num((1-rv)*100, 1)}%")

    if d.get("avisos"):
        L.append("")
        L.append("AVISOS SOBRE LOS DATOS")
        for av in d["avisos"][:4]:
            L.append(f"  · {av}")

    L.append("")
    L.append("GARANTÍA")
    if not res["fact"][i_opt]:
        mejor = float(max(res["p_gar"]))
        if d.get("fijos"):
            L.append(f"  ⚠ NO SE CUMPLE. Tu cartera da {_num(p_gar*100, 1)}% y exiges "
                     f"{PROB_GARANTIA:.0%}.")
            L.append(f"    No se cambia nada: se te dice qué estás aceptando.")
        else:
            L.append(f"  ⚠ NO SE CUMPLE. Ninguna cartera llega al {PROB_GARANTIA:.0%};")
            L.append(f"    la mejor posible es {_num(mejor*100, 1)}%. Se elige esa, "
                     f"no la más rentable.")
    L.append(f"  {_num(p_gar*100, 1)}% de los escenarios no pierden dinero a "
             f"{HORIZONTE_GARANTIA/12:.0f} años. Exiges {_num(PROB_GARANTIA*100)}%.")
    if HORIZONTE != HORIZONTE_GARANTIA:
        L.append(f"  {_num(p_largo*100, 1)}% a {HORIZONTE/12:.0f} años.")
    if p_gar < 1.0:
        L.append(f"  1 de cada {max(2, round(1/(1-p_gar)))} acaba por debajo de lo aportado; "
                 f"el 10% peor termina en {_num(p10)} € "
                 f"({('+' if p10-comp >= 0 else '') + _num(p10-comp)} €).")

    ventanas = d.get("ventanas")
    if ventanas:
        L.append(f"  En las {ventanas['n']} ventanas reales de "
                 f"{HORIZONTE / 12:.0f} años de la historia, se perdió dinero en "
                 f"{_num((1 - ventanas['probabilidad']) * 100, 1)}% y la peor "
                 f"({ventanas['peor_desde'][:7]} → {ventanas['peor_hasta'][:7]}) "
                 f"acabó en {_num(ventanas['peor'])} €.")

    L.append("")
    L.append(f"RESULTADO A {HORIZONTE/12:.0f} AÑOS POR DECILES  "
             f"(aportado {_num(comp)} €)")
    L.append("  cada fila es el 10% de los escenarios, del peor al mejor")
    L.append(f"  {'decil':<11}{'desde':>10}{'hasta':>11}{'mediana':>11}"
             f"{'beneficio':>12}{'%':>9}")
    for f in d["deciles"]:
        nombre = ("1  peor" if f["decil"] == 1 else
                  f"{len(d['deciles'])} mejor" if f["decile_final"] else
                  str(f["decil"]))
        L.append(f"  {nombre:<11}{_num(f['desde']):>10}{_num(f['hasta']):>11}"
                 f"{_num(f['mediana']):>11}"
                 f"{('+' if f['beneficio'] >= 0 else '') + _num(f['beneficio']):>12}"
                 f"{_num(f['beneficio_pct'], 1):>8}%")
    beneficio_medio = d["est_opt"]["E"] - comp
    L.append(f"  {'media':<11}{'':>10}{'':>11}{_num(d['est_opt']['E']):>11}"
             f"{('+' if beneficio_medio >= 0 else '') + _num(beneficio_medio):>12}"
             f"{_num(beneficio_medio / comp * 100, 1):>8}%")

    L.append("")
    L.append("QUÉ CUESTA Y QUÉ LA ROMPE")
    for c in d["comparaciones"]:
        dif = c["E"] - d["est_opt"]["E"]
        sdif = ("+" if dif >= 0 else "") + _num(dif)
        veredicto = "cumple" if c["p"] >= PROB_GARANTIA else "no cumple"
        L.append(f"  {c['etiqueta']:<18}{_num(c['E']):>9} € de media "
                 f"({sdif:>7} €), garantía {_num(c['p']*100, 1):>5}% -> {veredicto}")
    etiqueta = "tu cartera" if d.get("fijos") else "la cartera elegida"
    veredicto = "cumple" if p_gar >= PROB_GARANTIA else "NO cumple"
    L.append(f"  {etiqueta:<18}{_num(d['est_opt']['E']):>9} € de media, "
             f"garantía {_num(p_gar*100, 1):>5}% -> {veredicto}")

    L.append("")
    L.append("SIGUIENTE PASO")
    L.append("  1. python cartera.py --modo rebalanceo --init-estado --desde-cero")
    L.append("  2. pon tus participaciones y VL reales en salida/estado.json")
    L.append("  3. cada mes: python cartera.py --modo rebalanceo --forzar")
    L.append("")
    L.append("Resultados en salida/: informe.md, resultado.json, 2 gráficos,")
    L.append("balanceos.csv. Detalle técnico: --detalle")
    return "\n".join(L)


def escribir_informe(d, resumen, filas_balanceo=None, ruta=None):
    """El mismo resumen, con la tabla por horizonte y los límites del modelo."""
    ruta = ruta or RUTA_INFORME
    L = [f"# Informe de cartera — {date.today().isoformat()}", "", "```", resumen, "```", ""]

    L.append("## Garantía por horizonte")
    L.append("")
    L.append("| años | capital aportado | P(no perder) | percentil 10 |")
    L.append("|---|---|---|---|")
    for h in d["hitos"]:
        v = d["totales"][h]
        c = comprometido_en(h)
        L.append(f"| {h/12:.0f} | {_num(c)} € | {_num((v >= c).mean()*100, 1)}% | "
                 f"{_num(np.percentile(v, 10))} € |")

    L.append("")
    if filas_balanceo:
        anios = max(1.0, HORIZONTE / 12)
        veces = sum(f["probabilidad"] for f in filas_balanceo) / anios
        movido = sum(f["importe"] for f in filas_balanceo) / anios
        coste = movido * COSTE_TRASPASO
        L.append("## Balanceos")
        L.append("")
        L.append(f"- Traspasos esperados: **{_num(veces, 2)} al año**. El resto de meses "
                 f"basta con meter la aportación, sin vender nada.")
        L.append(f"- Importe medio traspasado: **{_num(movido)} € al año**.")
        if COSTE_TRASPASO > 0:
            L.append(f"- Coste de esos traspasos: **{coste:.2f} € al año**.")
        else:
            L.append("- Traspaso entre fondos en España: no tributa ni cuesta.")
        L.append("- Detalle mes a mes en `balanceos.csv`.")
        L.append("")
    v = d.get("ventanas")
    if v:
        L.append("## Ventanas reales de la historia")
        L.append("")
        L.append(f"Cada ventana de {HORIZONTE/12:.0f} años que cabe en los datos, "
                 f"empezando un mes más tarde cada vez: **{v['n']} ventanas**.")
        L.append("")
        L.append(f"- No se perdió dinero en **{_num(v['probabilidad']*100, 1)}%** de ellas.")
        L.append(f"- Mediana: {_num(v['mediana'])} €. Mejor: {_num(v['mejor'])} €.")
        L.append(f"- Peor: **{_num(v['peor'])} €** ({v['peor_desde'][:7]} → "
                 f"{v['peor_hasta'][:7]}), "
                 f"sobre {_num(v['aportado'])} € aportados.")
        L.append("- Detalle en `ventanas_reales.csv`.")
        L.append("")

    if d.get("deciles"):
        comp = d["res"]["comp_gar"]
        L.append(f"## Resultado por deciles a {HORIZONTE/12:.0f} años")
        L.append("")
        L.append(f"Cada fila es el 10% de los {_num(N_SIMS_FINAL)} escenarios, "
                 f"ordenados de peor a mejor. Sobre {_num(comp)} € aportados.")
        L.append("")
        L.append("| decil | desde | hasta | mediana | beneficio | % |")
        L.append("|---|---|---|---|---|---|")
        for f in d["deciles"]:
            nombre = ("1 (peor)" if f["decil"] == 1 else
                      f"{len(d['deciles'])} (mejor)" if f["decile_final"] else str(f["decil"]))
            L.append(f"| {nombre} | {_num(f['desde'])} € | {_num(f['hasta'])} € | "
                     f"{_num(f['mediana'])} € | "
                     f"{('+' if f['beneficio'] >= 0 else '') + _num(f['beneficio'])} € | "
                     f"{_num(f['beneficio_pct'], 1)}% |")
        L.append("")
        L.append("![Deciles](deciles.png)")
        L.append("")

    if d.get("proyeccion"):
        pry = d["proyeccion"]
        L.append("## Proyección mes a mes")
        L.append("")
        L.append(f"| año | aportado | P10 | mediana | P90 |")
        L.append("|---|---|---|---|---|")
        for anio in range(0, HORIZONTE // 12 + 1):
            k = min(anio * 12, len(pry["meses"]) - 1)
            L.append(f"| {anio} | {_num(pry['aportado'][k])} € | "
                     f"{_num(pry['p10'][k])} € | {_num(pry['p50'][k])} € | "
                     f"{_num(pry['p90'][k])} € |")
        L.append("")
        L.append("![Proyección](proyeccion.png)")
        L.append("")

    L.append("## Gráficos")
    L.append("")
    L.append("![Cartera inicial](cartera_inicial.png)")
    L.append("")
    L.append(f"![Distribución a {HORIZONTE/12:.0f} años](distribucion_final.png)")
    L.append("")
    L.append("## Cómo se ha calculado")
    L.append("")
    dat = d["datos"]
    L.append(f"- Ventana: {dat['desde']} → {dat['hasta']} ({dat['bloques']} bloques "
             f"anuales independientes, {dat['n_sims']:,} escenarios).")
    L.append(f"- Restricción: no perder el capital comprometido en al menos "
             f"{_num(PROB_GARANTIA*100)}% de los escenarios a {HORIZONTE_GARANTIA} meses, "
             f"con {_num(MARGEN_GARANTIA*100)} pp de margen.")
    L.append("- Objetivo: maximizar el valor esperado dentro de lo que cumple.")
    L.append("")

    L.append("## Límites de este informe")
    L.append("")
    L.append(f"- {dat['bloques']} bloques anuales es poco para estimar una cola: el "
             "resultado es indicativo, no una promesa.")
    L.append("- Los activos por defecto son proxies en USD convertidos a EUR; el riesgo "
             "divisa pesa más que el bono a tres años.")
    L.append("- Los costes son los del registro; tu plataforma puede cobrar otros.")
    L.append("- No es asesoramiento financiero.")
    open(ruta, "w", encoding="utf-8").write("\n".join(L) + "\n")
    return ruta


def planificar(forzar=False, seed=42, graficos=True, detalle=False):
    """Cálculo silencioso + resumen legible. El detalle técnico va tras --detalle."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        d = _planificar_detallado(forzar=forzar, seed=seed, graficos=graficos)

    if d["estado"] != "calculado":
        print("=" * ANCHO)
        print(f"NO SE RECALCULA — {d['motivo']}")
        print("=" * ANCHO)
        print("  Los pesos no se mueven por ruido del bootstrap. Si quieres")
        print("  recalcular igualmente: python cartera.py --modo planificar --forzar")
        print(f"  Los resultados siguen en salida/ (informe.md, resultado.json).")
        if detalle:
            print()
            print(buf.getvalue().rstrip())
        return d["politica"]

    esc_bal = bootstrap(d["retornos"], d["tipos"], HORIZONTE, 1_000, seed=seed + 1)
    filas = balanceos(d["w"], esc_bal, d["activos"], d["ap"], d["V0"])
    d["ventanas_filas"] = ventanas_reales(d["activos"], d["w"], d["retornos"],
                                          d["tipos"], d["ap"], d["V0"])
    d["ventanas"] = resumen_ventanas(d["ventanas_filas"])
    res = d["res"]
    # los hitos se anotan al cerrar cada periodo; el mes 0 es el capital inicial
    _, tot = simular_hitos(d["w"], res["esc_fin"], d["activos"], d["ap"], d["V0"],
                           hitos=list(range(1, HORIZONTE + 1)))
    H = np.column_stack([np.full(len(tot[1]), float(V_INICIAL))]
                        + [tot[k] for k in range(1, HORIZONTE + 1)])
    d["proyeccion"] = resumen_proyeccion(H, d["ap"], V_INICIAL)
    d["deciles"] = tabla_deciles(d["totales"][HORIZONTE], d["res"]["comp_gar"])
    for f in d["deciles"]:
        f["decile_final"] = f["decil"] == len(d["deciles"])
    texto = resumen_ejecutivo(d)
    print(texto)
    rutas = escribir_salidas(d, texto, filas)

    if detalle:
        print()
        print(buf.getvalue().rstrip())
    print(f"\n  salida/: {os.path.basename(rutas['resultado'])}, "
          f"{os.path.basename(rutas['cartera'])}, "
          f"{os.path.basename(rutas['distribucion'])}, informe.md, balanceos.csv")
    return d["politica"]



# ============================================================
# 10c. SALIDAS: GRÁFICOS, BALANCEOS Y RESULTADO
# ============================================================
def balanceos(w, esc, activos, aportaciones, V0=None, coste=COSTE_TRASPASO):
    """
    Con qué frecuencia hay que rebalancear y cuánto se mueve. Usa una submuestra
    de escenarios porque guarda la traza completa de compras y traspasos.
    """
    _, traza = simular(w, esc, activos, aportaciones, V0, coste, guardar=True)
    filas = []
    for t, (_, traspasos) in enumerate(traza):
        importe = np.abs(traspasos).sum(axis=1)
        filas.append(dict(mes=t + 1,
                          probabilidad=float((importe > 1e-6).mean()),
                          importe=float(importe.mean())))
    return filas


def escribir_balanceos(filas, ruta=None):
    """balanceos.csv: probabilidad de traspaso e importe medio por mes."""
    ruta = ruta or os.path.join(DIR_SALIDA, "balanceos.csv")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("mes;probabilidad_rebalanceo;importe_medio_traspasado\n")
        for fila in filas:
            f.write(f"{fila['mes']};{fila['probabilidad']:.4f};"
                    f"{fila['importe']:.2f}\n")
    return ruta


def graficar_cartera_inicial(activos, w, total, ruta=None):
    """Reparto inicial en euros, ordenado de mayor a menor."""
    ruta = ruta or os.path.join(DIR_SALIDA, "cartera_inicial.png")
    orden = [i for i in np.argsort(w) if w[i] > 0.0005]
    valores = [total * w[i] for i in orden]
    nombres = [activos[i]["nombre"] for i in orden]
    alto = 0.55 * max(3, len(orden)) + 1.4
    fig, ax = plt.subplots(figsize=(9, alto))
    barras = ax.barh(nombres, valores, color="#2b6cb0", height=0.6)
    maximo = max(valores) if valores else 1.0
    for barra, valor in zip(barras, valores):
        ax.text(barra.get_width() + maximo * 0.01, barra.get_y() + barra.get_height() / 2,
                f"{_num(valor)} €  ({_num(valor / total * 100, 1)}%)",
                va="center", fontsize=9)
    ax.set_xlim(0, maximo * 1.30)
    ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: _num(x)))
    ax.set_xlabel("euros")
    ax.set_title(f"Cartera inicial — {_num(total)} € comprometidos")
    ax.grid(axis="x", alpha=0.25)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)
    return ruta


def graficar_distribucion_final(valores, comprometido, ruta=None):
    """Distribución del valor final simulada, con lo aportado como referencia."""
    ruta = ruta or os.path.join(DIR_SALIDA, "distribucion_final.png")
    fig, ax = plt.subplots(figsize=(10, 5.2))
    ax.hist(valores, bins=60, color="#90cdf4", edgecolor="white")
    p10, p50, p90 = (float(np.percentile(valores, q)) for q in (10, 50, 90))
    ax.axvline(comprometido, color="#c53030", lw=2,
               label=f"aportado: {_num(comprometido)} €")
    ax.axvline(p50, color="#276749", lw=2, ls="--",
               label=f"mediana: {_num(p50)} €")
    ax.axvline(p10, color="#975a16", lw=1.5, ls=":",
               label=f"percentil 10: {_num(p10)} €")
    p_no_perder = float((valores >= comprometido).mean())
    ax.set_title(f"Valor de la cartera a {HORIZONTE / 12:.0f} años — "
                 f"{_num(N_SIMS_FINAL)} escenarios")
    ax.text(0.02, 0.94,
            f"no se pierde dinero en el {_num(p_no_perder * 100, 1)}% de los casos\n"
            f"percentil 90: {_num(p90)} €",
            transform=ax.transAxes, va="top", fontsize=9,
            bbox=dict(boxstyle="round", fc="white", ec="#cbd5e0"))
    ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: _num(x)))
    ax.set_xlabel("valor final (€)")
    ax.set_ylabel("escenarios")
    ax.legend(loc="upper right", fontsize=9)
    ax.grid(axis="y", alpha=0.25)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)
    return ruta


def escribir_resultado(d, extra=None):
    """resultado.json: todo lo que necesitas para no volver a mirar la consola."""
    activos, w, res = d["activos"], d["w"], d["res"]
    i = res["i_opt"]
    comprometido = res["comp_gar"]
    salida = dict(
        fecha=date.today().isoformat(),
        horizonte_meses=HORIZONTE,
        horizonte_anios=round(HORIZONTE / 12, 2),
        garantia_horizonte_meses=HORIZONTE_GARANTIA,
        capital_inicial=V_INICIAL,
        capital_comprometido=comprometido,
        garantia_exigida=PROB_GARANTIA,
        garantia_obtenida=float(res["p_gar"][i]),
        garantia_cumplida=bool(res["fact"][i]),
        pesos={a["id"]: round(float(p), 6) for a, p in zip(activos, w)},
        euros_iniciales={a["id"]: round(float(comprometido * p), 2)
                         for a, p in zip(activos, w)},
        esperado={k: round(float(d["est_opt"][k]), 2)
                  for k in ("E", "P10", "P50", "P90", "CVaR5", "Min")},
        por_horizonte={},
        datos=d["datos"],
    )
    for h in d["hitos"]:
        v = d["totales"][h]
        c = comprometido_en(h)
        salida["por_horizonte"][f"{h}_meses"] = dict(
            anios=round(h / 12, 2), aportado=round(c, 2),
            probabilidad_no_perder=round(float((v >= c).mean()), 4),
            mediana=round(float(np.percentile(v, 50)), 2),
            percentil_10=round(float(np.percentile(v, 10)), 2))
    if extra:
        salida.update(extra)
    guardar_json(RUTA_RESULTADO, salida)
    return RUTA_RESULTADO


def escribir_salidas(d, texto_resumen, filas_balanceo=None):
    """Todo lo que el usuario debe mirar: JSON, dos gráficos, balanceos e informe."""
    asegurar_carpetas()
    resumen_bal = None
    if filas_balanceo:
        anios = max(1.0, HORIZONTE / 12)
        resumen_bal = dict(
            media_por_anio=round(sum(f["probabilidad"] for f in filas_balanceo) / anios, 2),
            importe_medio_por_anio=round(
                sum(f["importe"] for f in filas_balanceo) / anios, 2),
            coste_medio_por_anio=round(
                sum(f["importe"] for f in filas_balanceo) * COSTE_TRASPASO / anios, 2),
            ruta=escribir_balanceos(filas_balanceo))
    if d.get("ventanas_filas"):
        escribir_ventanas(d["ventanas_filas"])
    rutas = dict(
        resultado=escribir_resultado(
            d, extra=dict(balanceos=resumen_bal, ventanas_reales=d.get("ventanas"),
                          deciles=[{k: v for k, v in f.items() if k != "decile_final"}
                                   for f in d["deciles"]])),
        deciles=graficar_deciles(d["deciles"], d["res"]["comp_gar"]),
        proyeccion=graficar_proyeccion(d["proyeccion"]),
        cartera=graficar_cartera_inicial(d["activos"], d["w"], d["res"]["comp_gar"]),
        distribucion=graficar_distribucion_final(
            d["totales"][HORIZONTE], d["res"]["comp_gar"]),
        informe=escribir_informe(d, texto_resumen, filas_balanceo))
    return rutas



def _escenario_ventana(retornos, tipos, inicio, n_periodos, sesiones):
    """Un escenario determinista con las fechas reales, no remuestreadas."""
    r_per = _retorno_periodo(retornos, sesiones)
    n_obs = len(retornos)
    idx = inicio + np.arange(n_periodos) * sesiones
    if idx[-1] + sesiones > n_obs:
        return None
    esc = {"rp": r_per.iloc[idx].to_numpy()[None, :, :]}
    if tipos.shape[1] > 0:
        y = tipos.to_numpy()
        esc["yt"] = y[idx][None]
        esc["yn"] = y[np.minimum(idx + sesiones, n_obs - 1)][None]
    return esc


def ventanas_reales(activos, w, retornos, tipos, ap, V0, n_periodos=None):
    """
    La misma cartera pasada por cada ventana real de la historia, mes a mes de
    inicio. Es la prueba que el bootstrap no puede dar: qué pasó de verdad.
    """
    n_periodos = n_periodos or HORIZONTE
    sesiones = SESIONES_POR_PERIODO
    span = n_periodos * sesiones
    aportado = comprometido_en(n_periodos)
    filas = []
    for inicio in range(0, len(retornos) - span + 1, sesiones):
        esc = _escenario_ventana(retornos, tipos, inicio, n_periodos, sesiones)
        if esc is None:
            continue
        filas.append(dict(
            desde=str(retornos.index[inicio].date()),
            hasta=str(retornos.index[inicio + span - 1].date()),
            final=float(np.asarray(simular(w, esc, activos, ap, V0)).ravel()[0]),
            aportado=aportado))
    return filas


def resumen_ventanas(filas):
    """Resume las ventanas reales: cuántas, cuántas pierden y la peor."""
    if not filas:
        return None
    finales = np.array([f["final"] for f in filas])
    aportado = filas[0]["aportado"]
    peor = min(filas, key=lambda f: f["final"])
    return dict(n=len(filas),
                probabilidad=float((finales >= aportado).mean()),
                mediana=float(np.median(finales)),
                peor=peor["final"], peor_desde=peor["desde"], peor_hasta=peor["hasta"],
                mejor=float(finales.max()), aportado=aportado)


def escribir_ventanas(filas, ruta=None):
    """ventanas_reales.csv: valor final de cada periodo real de la historia."""
    ruta = ruta or os.path.join(DIR_SALIDA, "ventanas_reales.csv")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("desde;hasta;valor_final;aportado;ganancia\n")
        for fila in filas:
            f.write(f"{fila['desde']};{fila['hasta']};{fila['final']:.2f};"
                    f"{fila['aportado']:.2f};{fila['final'] - fila['aportado']:.2f}\n")
    return ruta



def tabla_deciles(V, comp, n=10):
    """
    Reparte los escenarios en n tramos iguales de probabilidad, del peor al
    mejor, y da el valor mediano de cada tramo y el beneficio sobre lo aportado.
    """
    V = np.asarray(V, dtype=float).ravel()
    cortes = np.percentile(V, np.linspace(0, 100, n + 1))
    filas = []
    for i in range(n):
        bajo, alto = float(cortes[i]), float(cortes[i + 1])
        ultimo = i == n - 1
        sel = V[(V >= bajo) & (V <= alto if ultimo else V < alto)]
        if len(sel) == 0:
            sel = np.array([bajo])
        mediana = float(np.median(sel))
        filas.append(dict(
            decil=i + 1, desde=bajo, hasta=alto, mediana=mediana,
            beneficio=mediana - comp,
            beneficio_pct=(mediana - comp) / comp * 100.0,
            escenarios=int(len(sel))))
    return filas


def imprimir_deciles(filas, comp, etiqueta=""):
    """Tabla de deciles para la consola: del escenario más malo al mejor."""
    print()
    print(f"RESULTADO A {HORIZONTE/12:.0f} AÑOS POR DECILES — aportado {_num(comp)} €")
    print("=" * ANCHO)
    print("  cada fila es el 10% de los escenarios; de más desfavorable a más favorable")
    print(f"  {'decil':<10}{'desde':>11}{'hasta':>11}{'mediana':>11}"
          f"{'beneficio':>12}{'%':>9}")
    for f in filas:
        nombre = "1  peor" if f["decil"] == 1 else (
            f"{len(filas)} mejor" if f["decil"] == len(filas) else str(f["decil"]))
        print(f"  {nombre:<10}{_num(f['desde']):>11}{_num(f['hasta']):>11}"
              f"{_num(f['mediana']):>11}"
              f"{('+' if f['beneficio'] >= 0 else '') + _num(f['beneficio']):>12}"
              f"{_num(f['beneficio_pct'], 1):>8}%")
    return filas


def graficar_deciles(filas, comp, ruta=None):
    """Barras del valor mediano de cada decil, con lo aportado como referencia."""
    ruta = ruta or os.path.join(DIR_SALIDA, "deciles.png")
    fig, ax = plt.subplots(figsize=(10, 5.2))
    valores = [f["mediana"] for f in filas]
    colores = ["#c53030" if v < comp else "#2f855a" for v in valores]
    ax.bar(range(1, len(filas) + 1), valores, color=colores, alpha=0.85)
    ax.axhline(comp, color="#1a202c", lw=1.5, ls="--",
               label=f"aportado: {_num(comp)} €")
    for i, f in enumerate(filas, start=1):
        alto = f["mediana"]
        ax.text(i, alto, f"{_num(f['beneficio_pct'], 0)}%", ha="center",
                va="bottom", fontsize=8)
    ax.set_xticks(range(1, len(filas) + 1))
    etiquetas = ["1" + chr(10) + "peor"] + [str(i) for i in range(2, len(filas))]
    etiquetas.append(f"{len(filas)}" + chr(10) + "mejor")
    ax.set_xticklabels(etiquetas, fontsize=8)
    ax.set_xlabel("decil de escenarios (cada uno, el 10% de las simulaciones)")
    ax.set_ylabel("valor final (€)")
    ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: _num(x)))
    ax.set_title(f"Valor final a {HORIZONTE/12:.0f} años por deciles — "
                 f"{_num(comp)} € aportados")
    ax.legend(loc="upper left", fontsize=9)
    ax.grid(axis="y", alpha=0.25)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)
    return ruta



def resumen_proyeccion(H, ap, V0):
    """
    Percentiles del valor de la cartera mes a mes, más lo aportado hasta esa
    fecha. H tiene una fila por escenario y una columna por periodo.
    """
    H = np.asarray(H, dtype=float)
    aportado = V0 + np.concatenate([[0.0], np.cumsum(ap)])[:H.shape[1]]
    return dict(meses=np.arange(H.shape[1]),
                p10=np.percentile(H, 10, axis=0),
                p25=np.percentile(H, 25, axis=0),
                p50=np.percentile(H, 50, axis=0),
                p75=np.percentile(H, 75, axis=0),
                p90=np.percentile(H, 90, axis=0),
                aportado=aportado[:H.shape[1]])


def graficar_proyeccion(pry, ruta=None):
    """Abanico de percentiles mes a mes frente a lo aportado."""
    ruta = ruta or os.path.join(DIR_SALIDA, "proyeccion.png")
    anios = pry["meses"] / 12.0
    fig, ax = plt.subplots(figsize=(10, 5.4))
    ax.fill_between(anios, pry["p10"], pry["p90"], color="#2f855a", alpha=0.15,
                    label="P10 – P90")
    ax.fill_between(anios, pry["p25"], pry["p75"], color="#2f855a", alpha=0.3,
                    label="P25 – P75")
    ax.plot(anios, pry["p50"], color="#276749", lw=2, label="mediana")
    ax.plot(anios, pry["aportado"], color="#1a202c", lw=1.5, ls="--",
            label="aportado")
    ax.set_xlabel("años")
    ax.set_ylabel("valor de la cartera (€)")
    ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: _num(x)))
    ax.set_title("Proyección mes a mes de la cartera")
    ax.legend(loc="upper left", fontsize=9)
    ax.grid(alpha=0.25)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)
    return ruta


# ============================================================
# 11. MODO REBALANCEO
# ============================================================
def crear_estado_desde_politica(pol, activos, desde_cero=False):
    """
    Estado inicial. Con desde_cero=True las posiciones quedan a 0 y todo el
    capital entra como aportación del mes: es el caso de quien aún no ha
    invertido nada y quiere las órdenes de compra de la primera vez.
    """
    if desde_cero:
        fondos = {a["id"]: dict(participaciones=0.0, vl=100.0, valor=0.0) for a in activos}
        estado = dict(fecha=date.today().isoformat(), aportacion_mes=float(V_INICIAL),
                      fondos=fondos)
        guardar_json(RUTA_ESTADO, estado)
        print(f"estado.json creado desde cero: 0 € invertidos y "
              f"{_num(V_INICIAL)} € como aportación de este mes.")
        print("Las órdenes de la primera compra van a continuación.")
        return estado
    V0 = np.full(len(activos), V_INICIAL / len(activos))
    fondos = {}
    for i, a in enumerate(activos):
        vl = 100.0
        fondos[a["id"]] = dict(participaciones=round(V0[i] / vl, 6), vl=vl,
                               valor=round(float(V0[i]), 2))
    estado = dict(fecha=date.today().isoformat(), aportacion_mes=0.0, fondos=fondos)
    guardar_json(RUTA_ESTADO, estado)
    print(f"estado.json creado con {V_INICIAL:,.0f} € a partes iguales (VL=100).")
    print("Edítalo con tus participaciones y VL reales antes de operar.")
    return estado


def rebalanceo(forzar=False, init_estado=False, cerrar=False, graficos=True,
               desde_cero=False):
    """Revisa tus posiciones reales y emite las órdenes del mes."""
    activos = cargar_registro()
    validar_registro(activos)
    if cerrar:
        cerrar_mes()
        return

    print("=" * 84)
    print(f"REVISIÓN DE CARTERA — {date.today().isoformat()}")
    print("=" * 84)

    pol = cargar_politica(activos)
    vigente, motivo = politica_vigente(pol, activos)
    print(f"  política: {motivo}")
    if not vigente:
        print("  AVISO: la política no está vigente; usa --modo planificar. "
              "Se ejecuta la guardada.")

    estado = cargar_estado(activos, requerida=not init_estado)
    if init_estado:
        estado = crear_estado_desde_politica(pol, activos, desde_cero=desde_cero)

    V = valor_estado(estado, activos)
    ap = float(estado.get("aportacion_mes", 0.0))
    w_obj = pesos_objetivo(pol, activos)

    tab = tabla_deriva(activos, V, w_obj, ap)
    imprimir_deriva(tab, ap)

    ordenes, comprado, movido = calcular_ordenes(activos, V, w_obj, ap)
    vls = {a["id"]: float(estado["fondos"][a["id"]].get("vl", 0.0)) for a in activos}
    imprimir_ordenes(ordenes, movido, COSTE_TRASPASO, vls)

    if ordenes and abs(comprado - ap) > 0.01:
        print(f"  AVISO: compras {comprado:,.2f} € != aportación {ap:,.2f} €")

    if ordenes:
        total = float(V.sum())
        pesos_actuales = V / total if total > 0 else np.asarray(w_obj, dtype=float)
        anotar_historial(pol, pesos_actuales, ordenes, movido, forzar, activos)

    if graficos:
        print(f"  gráfico: {graficar_deriva(tab, os.path.join(DIR_GRAFICOS, 'deriva.png'))}")


# ============================================================
# 12. TESTS
# ============================================================
def _toy(n=3, banda=0.05):
    """Registro de prueba con n activos sintéticos de coste cero."""
    return [dict(id=f"A{i}", nombre=f"Activo {i}", clase="RV" if i < 2 else "RF",
                 modo="precio", ticker="X", moneda="EUR", fx="EUR",
                 ter=0.0, custodia=0.0, coste_op=0.0, rotacion=0.0, arrastre=0.0,
                 w_min=0.0, w_max=1.0, ap_min=0.0, banda=banda) for i in range(n)]


def _leer_referencia_binaria():
    """Ejecuta simulador.py y extrae su fila de percentiles para comparar."""
    import re
    import subprocess
    env = dict(os.environ, MPLBACKEND="Agg")
    r = subprocess.run([sys.executable, os.path.join(RAIZ, "simulador.py"),
                        "--rf", "9000", "--rv", "9000"],
                       capture_output=True, text=True, env=env, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(f"simulador.py falló: {r.stderr[-500:]}")
    patron = re.compile(r"^\s*75% \|\s*([\d,]+) \|\s*([\d,]+) \|\s*([\d,]+) \|"
                        r"\s*([\d,]+) \|\s*([\d,]+) \|\s*([\d,]+)", re.M)
    m = patron.search(r.stdout)
    if not m:
        raise RuntimeError("no se encontró la fila 75% en la salida de simulador.py")
    v = [float(x.replace(",", "")) for x in m.groups()]
    return dict(CVaR5=v[0], P5=v[1], P10=v[2], P50=v[3], P90=v[4], E=v[5])


def test_regresion_n2(verbose=True):
    """El motor en modo anual con 2 activos debe reproducir simulador.py."""
    global PERIODO, SESIONES_POR_PERIODO, FACTOR_TIEMPO, HORIZONTE, N_PERIODOS_BLOQUE
    previo = (PERIODO, SESIONES_POR_PERIODO, FACTOR_TIEMPO, HORIZONTE, N_PERIODOS_BLOQUE)
    PERIODO, SESIONES_POR_PERIODO, FACTOR_TIEMPO = "A", 252, 1.0
    HORIZONTE, N_PERIODOS_BLOQUE = 12, 1
    try:
        activos = ACTIVOS_REGRESION
        retornos, tipos, _ = descargar_activos(activos)
        esc = bootstrap(retornos, tipos, 12, N_SIMS_FINAL, seed=2,
                        sesiones=252, sesiones_bloque=252)
        ap = aportaciones_por_periodo(12)
        V0 = np.array([9000.0, 9000.0])
        nuevo = estadisticos(simular(np.array([0.75, 0.25]), esc, activos, ap, V0))
        ref = _leer_referencia_binaria()
        if verbose:
            print(f"    referencia (simulador.py): E={ref['E']:,.0f} "
                  f"P10={ref['P10']:,.0f} CVaR5={ref['CVaR5']:,.0f}")
            print(f"    motor nuevo (cartera.py) : E={nuevo['E']:,.0f} "
                  f"P10={nuevo['P10']:,.0f} CVaR5={nuevo['CVaR5']:,.0f}")
        fallos = []
        for clave in ("E", "P10", "CVaR5"):
            dif = abs(nuevo[clave] - ref[clave]) / ref[clave]
            if verbose:
                print(f"    {clave:<6} diferencia relativa: {dif:.2%}")
            if dif > 0.05:
                fallos.append(f"{clave} difiere {dif:.1%} (>5%)")
        return fallos
    finally:
        PERIODO, SESIONES_POR_PERIODO, FACTOR_TIEMPO, HORIZONTE, N_PERIODOS_BLOQUE = previo


def run_tests(con_regresion=True):
    """Batería de comprobaciones del motor; devuelve cuántas pasan."""
    resultados = []

    def check(nombre, fn):
        """Ejecuta un test y acumula su resultado sin abortar la batería."""
        try:
            fallos = fn() or []
            resultados.append((nombre, not fallos, "; ".join(fallos) if fallos else ""))
        except Exception as e:
            resultados.append((nombre, False, f"{type(e).__name__}: {e}"))

    def t_ventanas():
        """Comprueba que las ventanas reales se cuentan bien y son deterministas."""
        ret, tip, _ = descargar_activos(ACTIVOS_REGRESION)
        meses = 24
        V0 = np.array([9000.0, 9000.0])
        ap = aportaciones_por_periodo(meses)
        w = np.array([0.6, 0.4])
        filas = ventanas_reales(ACTIVOS_REGRESION, w, ret, tip, ap, V0, n_periodos=meses)
        esperadas = (len(ret) - meses * SESIONES_POR_PERIODO) // SESIONES_POR_PERIODO + 1
        if len(filas) != esperadas:
            return [f"{len(filas)} ventanas, se esperaban {esperadas}"]
        if any(f["final"] <= 0 for f in filas):
            return ["alguna ventana acaba con valor no positivo"]
        otra = ventanas_reales(ACTIVOS_REGRESION, w, ret, tip, ap, V0, n_periodos=meses)
        if filas[0]["final"] != otra[0]["final"]:
            return ["el resultado no es determinista"]
        return []

    def t_conservacion():
        """La aportación se conserva: no se crea ni se destruye dinero."""
        a = _toy(3)
        V = np.array([[6000.0, 3000.0, 1000.0]])
        w = np.array([0.5, 0.3, 0.2])
        V2, compras, _ = gestionar_periodo(V, w, 100.0, a, coste=0.0)
        if abs(V2.sum() - (V.sum() + 100.0)) > 1e-6:
            return [f"capital no conservado: {V2.sum():.6f}"]
        if abs(compras.sum() - 100.0) > 1e-6:
            return [f"compras {compras.sum():.6f} != 100"]
        if np.any(V2 < 0):
            return ["saldo negativo"]
        return []

    def t_sin_deriva():
        """Cartera en objetivo: no debe emitir ninguna orden."""
        a = _toy(3)
        w = np.array([0.5, 0.3, 0.2])
        ordenes, _, movido = calcular_ordenes(a, (w * 10000.0), w, 0.0)
        return [] if not ordenes and movido == 0 else [f"esperaba SIN ACCIÓN: {ordenes}"]

    def t_deriva_dispara():
        """Desvío por encima de la banda: debe traspasar exactamente el exceso."""
        a = _toy(3, banda=0.05)
        w = np.array([0.5, 0.3, 0.2])
        V = np.array([[6000.0, 3000.0, 1000.0]])    # A0 +10pp
        _, _, trasp = gestionar_periodo(V, w, 0.0, a, coste=0.0)
        if trasp[0, 0] >= 0:
            return [f"A0 debería vender, traspaso={trasp[0,0]:.2f}"]
        if abs(trasp[0, 0] + 1000.0) > 1e-6:
            return [f"A0 debería devolver 1.000 €, devuelve {-trasp[0,0]:.2f}"]
        return [] if abs(trasp.sum()) < 1e-6 else ["los traspasos no netean a cero"]

    def t_dentro_de_banda():
        """Desvío por debajo de la banda: no debe traspasar."""
        a = _toy(3, banda=0.05)
        w = np.array([0.5, 0.3, 0.2])
        V = np.array([[5250.0, 2850.0, 1900.0]])    # A0 +2.5pp
        _, _, trasp = gestionar_periodo(V, w, 0.0, a, coste=0.0)
        return [] if np.allclose(trasp, 0) else [f"no debía traspasar: {trasp}"]

    def t_reproducibilidad():
        """Misma semilla, mismos resultados."""
        rng = np.random.default_rng(0)
        base = rng.normal(0.01, 0.03, (200, 6, 2))
        a = _toy(2)
        ap = np.full(6, 10.0)
        v1 = simular(np.array([0.6, 0.4]), {"rp": base}, a, ap)
        v2 = simular(np.array([0.6, 0.4]), {"rp": base.copy()}, a, ap)
        return [] if np.array_equal(v1, v2) else ["resultados distintos con la misma entrada"]

    def t_registro_flexible():
        """El motor funciona con 2, 4 o 5 activos sin tocar código."""
        for act in (_toy(2), _toy(4), _toy(5)):
            w = np.full(len(act), 1.0 / len(act))
            gestionar_periodo(np.full((1, len(act)), 1000.0), w, 50.0, act)
        return []

    def t_pesos_validos():
        """Los pesos elegidos suman uno y no son negativos."""
        a = _toy(4)
        P = muestrear_pesos(a, 200, np.random.default_rng(3))
        if not np.allclose(P.sum(axis=1), 1.0, atol=1e-9):
            return ["algún peso no suma 1"]
        if np.any(P < -1e-12):
            return ["pesos negativos"]
        return []

    check("conservación de capital y compras = aportación", t_conservacion)
    check("cartera en objetivo → SIN ACCIÓN", t_sin_deriva)
    check("desvío +10pp con banda 5% → traspaso exacto al objetivo", t_deriva_dispara)
    check("desvío +2.5pp con banda 5% → no traspasa", t_dentro_de_banda)
    check("reproducibilidad con la misma semilla", t_reproducibilidad)
    check("registro con 2, 4 y 5 activos sin tocar el motor", t_registro_flexible)
    check("pesos válidos (suman 1, no negativos)", t_pesos_validos)
    if con_regresion:
        check("ventanas reales deterministas y bien contadas", t_ventanas)
        check("regresión N=2 contra simulador.py", test_regresion_n2)

    print("\n" + "=" * 72)
    print("TESTS")
    print("=" * 72)
    for nombre, ok, detalle in resultados:
        print(f"  {'OK ' if ok else 'FALLO'}  {nombre}" + (f"  → {detalle}" if detalle else ""))
    fallos = [r for r in resultados if not r[1]]
    print(f"\n  {len(resultados) - len(fallos)}/{len(resultados)} correctos")
    if fallos:
        raise SystemExit(1)


# ============================================================
# 13. PUNTO DE ENTRADA
# ============================================================
def validar_datos(activos):
    """Tabla de cobertura por fondo antes de gastar tiempo en simular."""
    print("=" * 80)
    print("VALIDACIÓN DE DATOS")
    print("=" * 80)
    print(f"{'id':<12}{'ticker':<20}{'desde':<12}{'hasta':<12}{'sesiones':>9}{'bloques':>8}")
    inicios, fallos = {}, []
    for a in activos:
        try:
            s = _descargar_serie(a["ticker"], FECHA_INI, FECHA_FIN)
            inicios[a["id"]] = s.index[0]
            print(f"{a['id']:<12}{a['ticker'][:19]:<20}{str(s.index[0].date()):<12}"
                  f"{str(s.index[-1].date()):<12}{len(s):>9}"
                  f"{bloques_disjuntos(len(s)):>8}")
        except Exception as e:
            fallos.append(a["id"])
            print(f"{a['id']:<12}{a['ticker'][:19]:<20}ERROR: {type(e).__name__}: {e}")

    if fallos:
        print(f"\n  sin datos: {fallos}. Revisa el ticker o usa un proxy con historia.")
    if not inicios:
        return False

    limitante = max(inicios, key=inicios.get)
    print(f"\n  el fondo que manda en la ventana común: {limitante} "
          f"(empieza {inicios[limitante].date()})")
    retornos, tipos, avisos = descargar_activos(activos)
    for x in avisos:
        print(f"  ⚠️  {x}")
    nb = bloques_disjuntos(len(retornos))
    print(f"  ventana común: {len(retornos)} sesiones "
          f"({retornos.index[0].date()} → {retornos.index[-1].date()}), {nb} bloques de 1 año")
    if nb < 10:
        print(f"  ⚠️  solo {nb} bloques independientes: el bootstrap pierde sentido.")
        print("     Opciones: ventana más larga (proxy con más historia), horizonte más")
        print("     corto, o aceptar que el resultado es indicativo.")
    return not fallos


def mostrar_rutas():
    """Dónde busca el script cada fichero, para no adivinar."""
    print("=" * 74)
    print("RUTAS")
    print("=" * 74)
    print(f"  directorio del script : {RAIZ}")
    print(f"  directorio de trabajo : {os.getcwd()}")
    print(f"  intérprete            : {sys.executable}")
    print()
    for etiqueta, ruta in (
        ("activos (editas tú)", RUTA_ACTIVOS_CSV),
        ("aportaciones (editas tú)", RUTA_APORTACIONES),
        ("parámetros (editas tú)", RUTA_PARAMETROS),
        ("política", RUTA_POLITICA),
        ("resultado", RUTA_RESULTADO),
        ("estado de cartera", RUTA_ESTADO),
        ("historial", RUTA_HISTORIAL),
        ("informe", RUTA_INFORME),
        ("gráficos", DIR_GRAFICOS),
    ):
        marca = "existe" if os.path.exists(ruta) else "no existe"
        print(f"  {etiqueta:<26}{ruta}")
        print(f"  {'':<26}[{marca}]")
    if not os.path.exists(RUTA_ACTIVOS_CSV):
        print("\n  Sin entrada/activos.csv se usa el registro incrustado en cartera.py.")
        print("  Para crear las plantillas: python cartera.py --plantilla")
    print("\n  Todos los ficheros se leen y escriben en el directorio del script,")
    print("  no en el directorio desde el que lo lanzas.")


def escribir_notebook(destino=None):
    """
    Genera el notebook de Colab con el motor incrustado. Se regenera desde este
    mismo fichero para que no haya dos versiones del código.
    """
    import json
    origen = os.path.join(RAIZ, "cartera.py")
    if not os.path.exists(origen):
        raise SystemExit(f"no encuentro {origen} para incrustarlo")
    codigo = open(origen, encoding="utf-8").read()
    destino = destino or os.path.join(RAIZ, "simulador_cartera.ipynb")

    def celda(texto, tipo="code"):
        """Construye una celda del notebook con el formato de nbformat."""
        d = {"cell_type": tipo, "metadata": {}, "source": texto.splitlines(True)}
        if tipo == "code":
            d.update(execution_count=None, outputs=[])
        return d

    celdas = [
        celda("""# Simulador de cartera con garantía de no pérdida

**Objetivo.** Encontrar la cartera con mayor rentabilidad esperada que **no pierda
dinero en al menos el 90% de los escenarios a 3 años**, simulando sobre horizontes
reales del pasado (block bootstrap de 2007-2024, que incluye 2008 y 2022).

**Qué hace este notebook**

1. Escribe el motor `cartera.py` (snapshot exacto del proyecto).
2. Comprueba la cobertura de datos de cada fondo.
3. Optimiza y escribe la política.
4. Muestra la probabilidad de no perder dinero en cada horizonte.

**Dos avisos**

- La restricción que manda es la garantía a 3 años; los suelos P10 y CVaR solo
  actúan como cota en el horizonte largo.
- El resultado sale de 16 bloques anuales. Es indicativo, no una promesa.
""", "markdown"),
        celda("!pip install -q yfinance\n"),
        celda("%%writefile cartera.py\n" + codigo),
        celda("""## 1. Configuración

| parámetro | qué controla |
|---|---|
| `HORIZONTE_GARANTIA` | meses en los que exiges la garantía (36 = 3 años) |
| `PROB_GARANTIA` | probabilidad exigida (0.90) |
| `tasa` de `RF_EFECTIVO` | rentabilidad del efectivo que asumes |
| `V_INICIAL` / `PLAN_ANUAL` | tu capital y tus aportaciones |
""", "markdown"),
        celda("""import importlib, json, numpy as np
import cartera as C
importlib.reload(C)

C.HORIZONTE_GARANTIA = 120
C.PROB_GARANTIA = 0.90
C.V_INICIAL = 1_000.0
C.PLAN_ANUAL = {0: 100.0, 1: 100.0, 2: 100.0}
C.TOTAL_COMPROMETIDO = C.V_INICIAL + sum(C.PLAN_ANUAL.values())

print("garantía exigida:", C.PROB_GARANTIA, "a", C.HORIZONTE_GARANTIA, "meses")
print("capital comprometido:", f"{C.TOTAL_COMPROMETIDO:,.0f} €")
print("activos:", [a["id"] for a in C.ACTIVOS])
"""),
        celda("## 2. Cobertura de datos\n\nEl fondo que empieza más tarde recorta la ventana de todos.",
              "markdown"),
        celda("C.validar_datos(C.cargar_registro())\n"),
        celda("## 3. Planificación\n\nEscribe `politica.json` con los pesos objetivo.", "markdown"),
        celda("pol = C.planificar(forzar=True, seed=42)\n"),
        celda("""## 4. Probabilidad de no perder, por horizonte

Una misma cartera puede garantizar el 90% a 5 años y no garantizarlo a 1. Si el
dinero puede hacer falta antes, la restricción debe evaluarse en ese plazo.
""", "markdown"),
        celda("""activos = C.cargar_registro()
pol = json.load(open("salida/politica.json"))
w = np.array([pol["pesos"][a["id"]] for a in activos])

ret, tip, _ = C.descargar_activos(activos)
V0 = np.full(len(activos), C.V_INICIAL / len(activos))
ap = C.aportaciones_por_periodo()
esc = C.bootstrap(ret, tip, C.HORIZONTE, 10_000, seed=2)

hitos = sorted({h for h in (12, 24, 36, 48, 60) if h <= C.HORIZONTE})
_, totales = C.simular_hitos(w, esc, activos, ap, V0, hitos=hitos)
print(f"{'horizonte':>10}{'capital':>12}{'P(no perder)':>14}{'P10':>12}")
for h in hitos:
    comp = C.comprometido_en(h)
    v = totales[h]
    print(f"{h/12:>7.1f}a{comp:>12,.0f}{(v >= comp).mean()*100:>13.1f}%"
          f"{np.percentile(v, 10):>12,.0f}")
"""),
        celda("## 5. Descargar la política", "markdown"),
        celda("""from google.colab import files
files.download("salida/politica.json")
"""),
    ]
    nb = dict(cells=celdas, nbformat=4, nbformat_minor=5,
              metadata=dict(kernelspec=dict(display_name="Python 3", name="python3"),
                            language_info=dict(name="python"),
                            colab=dict(provenance=[])))
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(nb, f, ensure_ascii=False, indent=1)
    print(f"  notebook escrito: {destino}  ({len(celdas)} celdas)")


def main(argv=None):
    """Punto de entrada: lee parámetros, despacha el modo y no devuelve nada."""
    p = argparse.ArgumentParser(description="Planificación y rebalanceo multi-activo")
    p.add_argument("--modo", choices=["planificar", "rebalanceo"], default="rebalanceo")
    p.add_argument("--forzar", action="store_true",
                   help="ignora caducidad de la política e idempotencia del historial")
    p.add_argument("--cerrar", action="store_true", help="marca el mes como ejecutado")
    p.add_argument("--init-estado", action="store_true", dest="init_estado",
                   help="crea estado.json con la política actual")
    p.add_argument("--desde-cero", action="store_true", dest="desde_cero",
                   help="con --init-estado: 0 EUR invertidos y todo como aportación")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--sin-graficos", action="store_true", dest="sin_graficos")
    p.add_argument("--validar", action="store_true",
                   help="comprueba cobertura de datos de cada fondo y sale")
    p.add_argument("--rutas", action="store_true",
                   help="muestra dónde se lee y escribe cada fichero")
    p.add_argument("--plantilla", action="store_true",
                   help="escribe activos.ejemplo.json para editar tus fondos")
    p.add_argument("--detalle", action="store_true",
                   help="añade el volcado técnico al resumen de la planificación")
    p.add_argument("--notebook", action="store_true",
                   help="regenera simulador_cartera.ipynb con este mismo motor")
    p.add_argument("--test", action="store_true", help="ejecuta los tests y sale")
    p.add_argument("--test-rapido", action="store_true", dest="test_rapido",
                   help="tests sin el de regresión (no reejecuta simulador.py)")
    args = p.parse_args(argv)
    faltan = [m for m in DEPENDENCIAS if importlib.util.find_spec(m) is None]
    if faltan and not (args.test or args.test_rapido):
        _sin_dependencias(faltan)
    asegurar_carpetas()

    if args.rutas:
        mostrar_rutas()
        return
    if args.plantilla:
        escribir_plantilla()
        return
    if args.notebook:
        escribir_notebook()
        return
    if args.validar:
        validar_datos(cargar_registro())
        return
    if args.test or args.test_rapido:
        run_tests(con_regresion=not args.test_rapido)
        return
    # Los parámetros de entrada/ no deben alterar los tests: se aplican al trabajar.
    aplicar_parametros()
    if args.modo == "planificar":
        planificar(forzar=args.forzar, seed=args.seed,
                   graficos=not args.sin_graficos, detalle=args.detalle)
    else:
        rebalanceo(forzar=args.forzar, init_estado=args.init_estado,
                   cerrar=args.cerrar, graficos=not args.sin_graficos,
                   desde_cero=args.desde_cero)


if __name__ == "__main__":
    main()
