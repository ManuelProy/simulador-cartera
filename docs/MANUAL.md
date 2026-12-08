# Manual de uso

Referencia completa de los ficheros de `entrada/`, los modos de ejecución y
la revisión mensual. Para la presentación del proyecto, ver el
[README](../README.md).

Decide cuánto va a cada fondo y qué operar cada mes, con un objetivo explícito:

> **maximizar la rentabilidad esperada sujeto a no perder dinero en al menos el
> 90% de los escenarios a 3 años.**

Simula con la historia real (block bootstrap de 2007-2024, que incluye 2008 y
2022), exige la garantía en el plazo elegido y escribe una política estable que
luego se ejecuta sin volver a simular.

## Instalación

```bash
pip install -r requirements.txt
```

O en un entorno propio, para no tocar tu Python del sistema:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Si falta alguna librería, el programa lo dice con el comando exacto en vez de
fallar a mitad de la descarga.

## Cálculo automático en GitHub

`.github/workflows/proyeccion.yml` ejecuta el plan el día 1 de cada mes, al
cambiar algo en `entrada/` o a mano desde la pestaña Actions. Deja el informe,
los gráficos y la tabla de deciles en `salida/` y los sube como artefacto
descargable de la ejecución.

## Uso

```bash
python cartera.py --modo planificar     # calcula los pesos objetivo -> politica.json
python cartera.py --modo rebalanceo     # lee la cartera real -> órdenes del mes
python cartera.py --test                # comprueba que todo sigue cuadrando
python cartera.py --rutas               # dónde lee y escribe cada fichero
python cartera.py --notebook            # regenera el notebook de Colab
python cartera.py --modo planificar --detalle   # añade el volcado técnico
```

La primera vez en modo rebalanceo:

```bash
python cartera.py --modo rebalanceo --init-estado   # crea estado.json (demo)
python cartera.py --modo rebalanceo --init-estado --desde-cero   # sin nada invertido
```

## Estructura de carpetas

```
simulador-cartera/
├── cartera.py            el motor, no hace falta tocarlo
├── entrada/              LO QUE ALIMENTAS TÚ
│   ├── activos.csv       fichas de tus fondos
│   ├── aportaciones.csv  cuánto y cuándo pones dinero
│   └── parametros.json   capital, horizonte y garantía
└── salida/               LO QUE GENERA EL PROGRAMA
    ├── informe.md        resumen legible con los gráficos
    ├── resultado.json    pesos, euros, garantía y percentiles
    ├── cartera_inicial.png     reparto inicial en euros
    ├── distribucion_final.png  valor final simulado
    ├── deciles.png        valor final por deciles, del peor al mejor
    ├── proyeccion.png     abanico P10-P90 mes a mes
    ├── balanceos.csv     probabilidad de traspaso mes a mes
    ├── ventanas_reales.csv  la cartera pasada por cada periodo real
    ├── politica.json     la política que ejecuta el rebalanceo
    ├── estado.json       tus posiciones reales (lo editas tú)
    └── historial.csv     qué se ordenó cada mes
```

**Guía detallada, campo por campo: `entrada/LEEME.md`.**

Solo se editan los tres ficheros de `entrada/`. Todo lo demás es salida del
programa: si lo cambias a mano, la próxima ejecución lo sobrescribe.

### `entrada/activos.csv`

Cuatro columnas obligatorias y el resto opcional:

```csv
id;nombre;clase;ticker
RV_MUNDO;MSCI World;RV;^990100-USD-STRD
RF_IG;Credito corporativo IG;RF;LQD
RF_EFECTIVO;Monetario o cuenta remunerada;RF;EFECTIVO;fijo;;;0,10;5;0;100;1,5
```

| columna | obligatoria | qué es |
|---|---|---|
| `id` | sí | nombre corto sin espacios |
| `nombre` | no | como quieres verlo en los gráficos |
| `clase` | sí | `RV` o `RF` |
| `ticker` | sí | símbolo de Yahoo Finance (o `EFECTIVO` si es efectivo) |
| `modo` | no | `precio` (por defecto), `tipos` o `fijo` |
| `ter_pct` | no | gasto corriente en %, por defecto 0,20 |
| `banda_pct` | no | desviación tolerada antes de traspasar, por defecto 5 |
| `w_min_pct` / `w_max_pct` | no | peso mínimo y máximo admitido |
| `tasa_pct` | solo `modo=fijo` | rentabilidad anual del efectivo |

### `entrada/aportaciones.csv`

Una fila por mes. Los meses que no aparecen son cero.

```csv
fecha;importe
2026-12;1000
2027-01;100
```

### `entrada/parametros.json`

```json
{
  "capital_inicial": 1000,
  "horizonte_meses": 120,
  "garantia_horizonte_meses": 120,
  "garantia_probabilidad": 0.90,
  "escenarios": 30000,
  "semilla": 42
}
```

`escenarios` son los sorteos del bootstrap. Subirlo reduce el ruido del sorteo,
no la incertidumbre de verdad: eso lo mide `ventanas_reales.csv`, que pasa la
cartera por cada periodo de 10 años que cabe en la historia.

El separador y el decimal dan igual: se aceptan `;` y `,`, o `,` y `.`.
`python cartera.py --rutas` te dice dónde está cada cosa y
`python cartera.py --validar` comprueba que hay datos de cada fondo.

## El objetivo y la restricción

Tres parámetros al principio de `cartera.py`:

| parámetro | por defecto | qué hace |
|---|---|---|
| `HORIZONTE_GARANTIA` | `36` | meses en los que se exige no perder |
| `PROB_GARANTIA` | `0.90` | probabilidad mínima de no perder en ese plazo |
| `MARGEN_GARANTIA` | `0.01` | holgura para no elegir una cartera clavada en el límite |

La garantía es **la restricción que manda**. Los suelos P10 y CVaR 5% del
horizonte completo están como cota y casi nunca filtran.

Con el registro por defecto y 90% a 3 años el resultado es incómodo y honesto:
para cumplirlo hacen falta unos dos tercios en activos sin riesgo. La renta
variable que aguanta ese 90% a tres años es del orden del 10%, no del 65%.

Si el plazo de garantía no se cumple con ninguna cartera, el script no finge:
avisa, dice cuánto es lo máximo alcanzable, y elige la cartera que **más**
cumple la garantía en vez de la más rentable.

## Empezar de cero

Hay dos formas de no tener nada invertido, y no son la misma:

- **Tienes el capital y lo vas a colocar ahora.** El plan ya asume 18.000 €
  disponibles; solo crea el estado vacío y ejecuta la compra inicial:

  ```bash
  python cartera.py --modo rebalanceo --init-estado --desde-cero
  ```

- **El capital entra poco a poco con las aportaciones.** Pon `V_INICIAL = 0` y
  ajusta `PLAN_ANUAL` a tu ritmo real, por ejemplo `{0: 1200, 1: 1200, 2: 1200}`
  para 100 €/mes. El motor arranca vacío y la cartera se construye sola.

El simulador binario antiguo (`simulador.py`) también arranca por defecto en cero;
si quieres el estado histórico del que salió, pásalo explícito:
`python simulador.py --rf 9000 --rv 9000`.

## Registros de activos

Hay dos listas incrustadas y puedes sustituirlas con `activos.json`:

- `ACTIVOS_LARGO` **(por defecto)** — proxies de índice con historia desde 2007:
  MSCI World, emergentes, crédito IG, ligado a inflación, high yield y efectivo.
  Son USD convertidos a EUR, así que meten riesgo divisa; a cambio la muestra
  incluye 2008. 16 bloques independientes.
- `ACTIVOS_EUR_CORTO` — los ETF de fondos europeos (IWDA, IEAC, IBCI...). Más
  fieles a lo que comprarás, pero empiezan en 2009: **no contienen ninguna
  crisis**, y toda garantía calculada con ellos sale optimista.

## Poner tus fondos

**Opción A — sin tocar código.** Genera la plantilla, edítala y renómbrala:

```bash
python cartera.py --plantilla      # escribe activos.ejemplo.json
mv activos.ejemplo.json activos.json
python cartera.py --validar        # comprueba que hay datos de cada fondo
```

Mientras exista `activos.json`, el script ignora el registro incrustado.

**Opción B — editar la lista** al principio de `cartera.py`. Es lo mismo.

### Qué significa cada campo

| campo | qué poner | de dónde sale |
|---|---|---|
| `id` | nombre corto, sin espacios | tú |
| `nombre` | nombre del fondo | tú |
| `clase` | `"RV"` o `"RF"` | tú |
| `modo` | `"precio"`, `"tipos"` (RF con duración) o `"fijo"` (tasa constante) | tú |
| `ticker` | símbolo de Yahoo Finance (no se usa si `modo="fijo"`) | Yahoo Finance |
| `moneda` | `"EUR"` o `"USD"` | ficha |
| `fx` | `"EUR"`, `"convertir"` o `"cubierto"` | ficha |
| `tasa` | rentabilidad anual del efectivo, solo si `modo="fijo"` | supuesto tuyo |
| `ter` | gasto corriente, en tanto por uno (`0.0020` = 0,20%) | DFI / KID |
| `custodia` | comisión de tu plataforma | tu plataforma |
| `banda` | desviación que toleras antes de traspasar (`0.05` = 5 pp) | tú |
| `w_min` / `w_max` | peso mínimo y máximo admitido | tú |
| `duracion` / `convexidad` | solo si `modo="tipos"` | ficha del fondo RF |

Un fondo español de inversión colectiva **no suele tener ticker en Yahoo**. Usa el
ETF o índice equivalente como proxy y anótalo en `nombre`. La simulación será la del
índice, no la del fondo; para pesos y riesgo es suficiente, para el TER exacto no.

## Notebook para Google Colab

`simulador_cartera.ipynb` es autosuficiente: lleva el motor dentro y no necesita
GitHub ni subir ficheros. Súbelo a Colab, ejecuta las celdas en orden y descarga
el `politica.json` resultante.

## Avisos que el propio script te dará

- **Ventana de datos.** Manda el fondo que empieza más tarde. `--validar` te dice
  cuál te está recortando la historia. Con 16 bloques, la cola está mal estimada:
  el resultado es indicativo, no una promesa.
- **Divisa.** Si todos los activos son USD convertidos, a tres años el EUR/USD
  pesa más que los bonos. Por eso el efectivo en EUR es el único que sostiene
  una garantía del 90%.
- **No es asesoramiento.** El resultado depende de 2007-2024 y de los parámetros
  que le metas.

## Revisión mensual

```bash
# cada mes
python cartera.py --modo rebalanceo --forzar
# tras ejecutar las órdenes en tu plataforma
python cartera.py --modo rebalanceo --cerrar
```

`--forzar` es necesario para emitir un mes nuevo si ya hay órdenes pendientes.
La política solo se recalcula cuando caduca (3 meses) o cambian los parámetros:
`python cartera.py --modo planificar --forzar`.
