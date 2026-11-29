# Simulador de cartera con garantía de no pérdida

Decide cuánto va a cada fondo y qué operar cada mes, con un objetivo explícito:

> **maximizar la rentabilidad esperada sujeto a no perder dinero en al menos el
> 90% de los escenarios a 3 años.**

Simula con la historia real (block bootstrap de 2007-2024, que incluye 2008 y
2022), exige la garantía en el plazo elegido y escribe una política estable que
luego se ejecuta sin volver a simular.

## Instalación

```bash
pip install numpy pandas yfinance matplotlib
```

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
