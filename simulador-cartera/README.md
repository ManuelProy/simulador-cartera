# Simulador de cartera

Decide cuánto va a cada fondo y qué operar cada mes. Simula con la historia real
(block bootstrap), aplica dos suelos de riesgo y escribe una política estable que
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
```

La primera vez en modo rebalanceo:

```bash
python cartera.py --modo rebalanceo --init-estado   # crea estado.json (demo)
```

Y edita `estado.json` con tus participaciones y VL reales.

## Poner tus fondos

**Opción A — sin tocar código.** Genera la plantilla, edítala y renómbrala:

```bash
python cartera.py --plantilla      # escribe activos.ejemplo.json
mv activos.ejemplo.json activos.json
python cartera.py --validar        # comprueba que hay datos de cada fondo
```

Mientras exista `activos.json`, el script ignora el registro incrustado.

**Opción B — editar la lista `ACTIVOS`** al principio de `cartera.py`. Es lo mismo.

### Qué significa cada campo

| campo | qué poner | de dónde sale |
|---|---|---|
| `id` | nombre corto, sin espacios | tú |
| `nombre` | nombre del fondo | tú |
| `clase` | `"RV"` o `"RF"` | tú |
| `modo` | `"precio"` (normal) o `"tipos"` (RF con duración) | tú |
| `ticker` | símbolo de Yahoo Finance | Yahoo Finance |
| `moneda` | `"EUR"` o `"USD"` | ficha |
| `fx` | `"EUR"`, `"convertir"` o `"cubierto"` | ficha |
| `ter` | gasto corriente, en tanto por uno (`0.0020` = 0,20%) | DFI / KID |
| `custodia` | comisión de tu plataforma | tu plataforma |
| `banda` | desviación que toleras antes de traspasar (`0.05` = 5 pp) | tú |
| `w_min` / `w_max` | peso mínimo y máximo admitido | tú |
| `duracion` / `convexidad` | solo si `modo="tipos"` | ficha del fondo RF |

Un fondo español de inversión colectiva **no suele tener ticker en Yahoo**. Usa el
ETF o índice equivalente como proxy y anótalo en `nombre`. La simulación será la del
índice, no la del fondo; para pesos y riesgo es suficiente, para el TER exacto no.

## Avisos que el propio script te dará

- **Ventana de datos.** Manda el fondo que empieza más tarde. Hoy son 13 bloques
  independientes: pocos. `--validar` te dice cuál te está recortando la historia.
- **Los suelos no filtran.** Con 5 años de horizonte los pasa hasta una cartera
  100% de renta fija. El script lo avisa; si quieres que filtren, súbelos.
- **No es asesoramiento.** El resultado depende de 2009-2024 y de los parámetros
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
