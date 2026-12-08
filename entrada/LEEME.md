# Cómo rellenar la entrada

Tres ficheros. Los abres con TextEdit, Numbers o Excel, los editas y los guardas.
Las líneas que empiezan por `#` en los CSV se ignoran, así que puedes anotar lo
que quieras sin romper nada.

Comprobación rápida después de editar:

```bash
python cartera.py --rutas      # dónde está cada fichero
python cartera.py --validar    # hay datos de cada fondo y llegan a tiempo
```

## 1. `activos.csv` — las fichas de tus fondos

Solo `id`, `nombre`, `clase` y `ticker` son obligatorios. El resto tiene valores
por defecto.

| campo | qué poner | de dónde sale |
|---|---|---|
| `id` | nombre corto sin espacios | lo eliges tú |
| `nombre` | como quieres verlo en el informe | lo eliges tú |
| `clase` | `RV` o `RF` | lo eliges tú según el fondo |
| `ticker` | símbolo de Yahoo Finance | ver más abajo |
| `modo` | `precio`, `tipos` o `fijo` | `precio` casi siempre |
| `moneda` | `EUR` o `USD` | ficha del fondo |
| `fx` | `convertir`, `cubierto` o `EUR` | ficha: ¿cubre la divisa? |
| `ter_pct` | gasto corriente anual en % | **DFI, apartado Gastos** |
| `banda_pct` | desvío tolerado antes de traspasar | decisión tuya, 5 es razonable |
| `w_min_pct` / `w_max_pct` | peso mínimo y máximo | decisión tuya |
| `tasa_pct` | solo `modo=fijo`: lo que rinde tu efectivo | tu cuenta o monetario |
| `duracion` | solo `modo=tipos`: duración en años | ficha del fondo de bonos |

**El ticker.** Un fondo español de inversión colectiva no está en Yahoo Finance.
Lo que se busca es el **índice o el ETF equivalente**:

- MSCI World → `^990100-USD-STRD` o `IWDA.AS`
- S&P 500 → `^GSPC` o `SPY`
- Crédito corporativo IG → `LQD`
- Ligados a inflación → `TIP`
- Bono USA 5 años (por tipos) → `^FVX`
- Efectivo → `EFECTIVO` (texto literal, no es un ticker)

La simulación será la del índice, no la de tu fondo. Para pesos y riesgo es
suficiente; para el TER exacto no, y por eso el TER se pone a mano.

## 2. `aportaciones.csv` — cuánto entra y cuándo

Una fila por mes, `AAAA-MM;importe`. El primer mes de la lista es el mes 0 del
plan. Un mes que no escribas cuenta como cero, así que puedes dejar huecos.

## 3. `parametros.json` — la simulación

| campo | qué es | efecto si lo subes |
|---|---|---|
| `capital_inicial` | lo que metes hoy | cambia el capital comprometido |
| `horizonte_meses` | cuántos meses simula | más horizonte, más dispersión |
| `garantia_horizonte_meses` | plazo en el que exiges no perder | más plazo, más renta variable admite |
| `garantia_probabilidad` | 0,90 = 90% de los casos | más exigencia, más efectivo |
| `escenarios` | sorteos del bootstrap | solo reduce el ruido del sorteo |
| `margen_garantia` | holgura sobre el 90% | evita elegir una cartera al límite |
| `suelo_p10_frac` | suelo del percentil 10 | cota inferior de valor final |
| `suelo_cola_frac` | suelo del CVaR 5% | cota del peor 5% |
| `semilla` | semilla aleatoria | cambia el sorteo, no el problema |

Si `garantia_horizonte_meses` no cabe en `horizonte_meses`, el programa avisa y
no arranca.

## Antes de la primera compra: qué mirar y qué no

**El TER, sí.** Es obligatorio publicarlo y está en el DFI (documento de datos
fundamentales), que tu plataforma tiene que darte antes de suscribir. Si no lo
encuentras, ese fondo no se compra. Va en `ter_pct` en %, tal cual: `0,20` para
un 0,20%.

**La rentabilidad pasada, no.** No la uses para elegir fondo. El modelo simula
con índices precisamente para no caer en eso, y un fondo que rindió mucho los
últimos tres años no dice nada de los próximos diez. La rentabilidad solo sirve
para una cosa: **comprobar que el fondo hace su trabajo**. Compara su rentabilidad
a 5 años con la de su índice; si se queda más de medio punto anual por debajo de
lo que explica el TER, el fondo es caro o replica mal.

Lo que sí conviene mirar antes de comprar:

1. **ISIN** del fondo que vas a comprar, para no confundir clases.
2. **Índice que replica** y que sea el que estás simulando. Un "MSCI World" con
   cobertura de divisa no es el mismo activo que sin ella.
3. **TER**, y aparte la **comisión de custodia** de tu plataforma, si la cobra.
4. **Divisa y cobertura**: si el fondo cubre el EUR/USD, pon `fx=cubierto`.
5. **Mínimo de suscripción**: si es 500 €, con 287 € no puedes abrir esa posición.
6. **Fondo o ETF**: el traspaso entre fondos españoles no tributa; vender un ETF
   sí. Si vas a rebalancear, importa.

No hace falta que entres a la plataforma a mirar rentabilidades de varios fondos
para comparar. Con el índice simulado, el TER y la cobertura tienes lo que el
modelo necesita.

## Errores que rompen el fichero

- Poner `0.002` en `ter_pct` cuando querías decir 0,20%. El campo va en %, no en
  tanto por uno.
- Usar el nombre comercial del fondo como `ticker`. El ticker es de Yahoo Finance
  o la palabra `EFECTIVO`.
- Dejar `w_min_pct` mayor que `w_max_pct`.
- Poner `clase` en minúsculas o con otro texto que no sea `RV` o `RF`.
- Repetir un `id`.

## Si ya has decidido los pesos: `pesos_fijos`

Añade esto a `parametros.json` y el programa deja de optimizar: evalúa tu
cartera y te dice qué garantía tiene.

```json
"pesos_fijos": {"RV_MUNDO": 0.70, "RF_IG": 0.30}
```

Los ids son los de `activos.csv` y tienen que sumar 1. Los que no aparezcan
cuentan como cero. `--modo rebalanceo` usará esos pesos para las órdenes del mes.

## Capacidad de ahorro

El importe mensual no cambia la probabilidad de no perder: cambia el tamaño del
resultado. Con 70/30 a 10 años, la garantía se queda entre el 86% y el 87% tanto
aportando 50 €/mes como 250 €/mes. Lo que sí la mueve es el peso en bolsa y el
horizonte.

Por eso, si tu capacidad de ahorro cambia, basta con editar `aportaciones.csv`:
no hace falta recalcular ni reoptimizar nada.

## Deciles

`deciles.png`, la tabla del informe y `resultado.json` reparten los 30.000
escenarios en diez tramos iguales, del peor al mejor, y dan el valor mediano de
cada tramo con el beneficio sobre lo aportado. El decil 1 es el 10% de
escenarios más malos; el 10, el 10% más favorables.
