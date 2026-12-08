# Metodología

Cómo se pasa de una serie de precios a una tabla de deciles. Todo lo que hay
aquí está implementado en `cartera.py`; el nombre de la función va entre
paréntesis para poder seguirlo en el código.

## 1. Datos

Precios de cierre ajustados por dividendos (Yahoo Finance). Cada activo declara
su divisa y si hay que convertirla al euro (`fx`). La ventana común empieza en
la fecha del activo más joven y termina en el último dato disponible.

Los fondos sin serie pública se sustituyen por un índice proxy con más historia.
La sustitución se anota en `entrada/activos.csv` y no se hace a escondidas.

(`descargar_activos`, `validar_datos`)

## 2. Aportaciones

Un vector de importes, uno por mes (`entrada/aportaciones.csv`). El capital
inicial entra en el periodo 0. Todas las trayectorias comparten el mismo vector:
la incertidumbre está en los mercados, no en cuánto ahorras.

(`aportaciones_por_periodo`)

## 3. Bootstrap por bloques

En vez de remuestrear meses sueltos, se remuestrean **años completos** con el
mismo índice de fechas para todos los activos. Dos motivos:

- Los meses no son independientes: una caída se prolonga varios meses.
- Remuestrear por separado cada activo rompería la correlación entre ellos, y
  una cartera sin correlación parece mucho más segura de lo que es.

Con 24 años de historia caben 24 bloques independientes. A partir de ahí, más
escenarios no añaden información: solo suavizan el ruido.

(`bootstrap`, `bloques_disjuntos`)

## 4. Simulación

30.000 escenarios por defecto (`escenarios` en `parametros.json`). Cada periodo:
se aporta, se aplica el coste de operación, se rebalancea si toca, se aplica el
retorno del bloque y se descuentan los gastos anuales prorrateados.

(`simular`, `_recorrer`, `gestionar_periodo`)

## 5. Costes

- `ter_pct`: comisión del fondo, prorrateada mensual.
- `custodia_pct`: custodia de la plataforma.
- `coste_op_bps`: coste por operación.
- `rotacion_pct`: proporción de la cartera que rota al año.
- `arrastre_pct`: coste implícito del producto (horquilla, spread).

(`gasto_anual`)

## 6. Garantía y restricciones

La restricción central es:

    P(V_final >= capital comprometido) >= garantia_probabilidad

Con `garantia_probabilidad` al 90 % por defecto. El capital comprometido es el
inicial más todas las aportaciones, incluidos los meses futuros. No es «no
perder con lo que llevas puesto», es «recuperar todo lo que vas a poner».

Se añaden dos suelos de cola: P10 y CVaR al 5 %, que evitan que una cartera pase
el filtro a costa de un desastre infrecuente.

(`comprometido_en`, `optimizar`, `estadisticos`)

## 7. Ventanas reales

El bootstrap mezcla años que nunca coincidieron. Para contrarrestarlo se recorre
la historia con ventanas móviles de diez años y se simula dentro de cada una.
Con datos desde 2000 salen 81 ventanas reales: sirven para ver lo que ocurrió en
periodos concretos, no en un mundo sintético.

(`ventanas_reales`)

## 8. Deciles

El vector de 30.000 valores finales se ordena y se corta por los percentiles
0, 10, 20... 100. De cada tramo se da la mediana y el beneficio sobre lo
aportado. Es una lectura de la forma de la distribución, no un resumen: dos
carteras con la misma media pueden tener colas muy distintas.

(`tabla_deciles`, `graficar_deciles`)

## 9. Proyección mes a mes

Se guardan los valores de cada escenario al cierre de cada mes y se calculan los
percentiles 10, 25, 50, 75 y 90. El resultado es el abanico de
`salida/proyeccion.png`, con la línea de lo aportado como referencia.

(`simular_hitos`, `resumen_proyeccion`, `graficar_proyeccion`)

## 10. Rebalanceo por bandas

Cada activo tiene un peso objetivo y una banda. Se opera solo cuando el desvío
supera la banda, y se corrige primero con las aportaciones (comprar lo que falta)
antes que vendiendo. El traspaso entre fondos en España no tributa, pero cada
traspaso cuesta, así que el umbral importa.

(`tabla_deriva`, `calcular_ordenes`)

## 11. Reproducibilidad

- Semilla fija (`semilla`, 42 por defecto): dos ejecuciones con los mismos datos
  dan el mismo resultado.
- `--test` ejecuta 9 comprobaciones, incluida una regresión contra
  `simulador.py`, el motor original de dos clases, con tolerancia del 5 %.
- Los escenarios de exploración y los finales usan semillas distintas para que
  la búsqueda no se contamine con el ruido de la evaluación.

(`run_tests`, `_leer_referencia_binaria`)

## 12. Limitaciones

- **Pocos bloques independientes.** 24 años de bolsa y 16 de renta fija en euros
  son dos o tres ventanas de diez años. Las colas están mal estimadas por
  construcción, y más escenarios no lo arreglan.
- **El óptimo no es estable.** Tres proxies de renta fija parecidos dan 84 %, 90 %
  y 24 % de bolsa. Por eso existe `pesos_fijos`: decide tú y usa el modelo para
  medir, no para elegir.
- **Sesgo de muestra.** El periodo 2010-2024 fue alcista en bolsa y en bonos.
  Cualquier backtest que acabe ahí tiende a sonreír.
