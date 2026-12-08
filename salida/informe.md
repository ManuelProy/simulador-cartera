# Informe de cartera — 2026-12-08

```
==============================================================================
DECISIÓN — 12.500 € comprometidos (500 de inicio + 12.000 en aportaciones)
==============================================================================
      9.375 €    75,0%   MSCI World (IE00BYX5NX33)
      3.125 €    25,0%   RF corta EUR (IE0004ZP1ND3)

  Renta variable 75,0%   |   renta fija y efectivo 25,0%

GARANTÍA
  ⚠ NO SE CUMPLE. Tu cartera da 86,0% y exiges 90%.
    No se cambia nada: se te dice qué estás aceptando.
  86,0% de los escenarios no pierden dinero a 10 años. Exiges 90%.
  1 de cada 7 acaba por debajo de lo aportado; el 10% peor termina en 11.707 € (-793 €).
  En las 81 ventanas reales de 10 años de la historia, se perdió dinero en 0,0% y la peor (2010-02 → 2020-03) acabó en 15.513 €.

RESULTADO A 10 AÑOS POR DECILES  (aportado 12.500 €)
  cada fila es el 10% de los escenarios, del peor al mejor
  decil           desde      hasta    mediana   beneficio        %
  1  peor         4.880     11.707     10.383      -2.117   -16,9%
  2              11.707     13.461     12.674        +174     1,4%
  3              13.461     14.853     14.182      +1.682    13,5%
  4              14.853     16.119     15.507      +3.007    24,1%
  5              16.119     17.389     16.775      +4.275    34,2%
  6              17.389     18.677     18.004      +5.504    44,0%
  7              18.677     20.087     19.351      +6.851    54,8%
  8              20.087     21.870     20.926      +8.426    67,4%
  9              21.870     24.471     22.983     +10.483    83,9%
  10 mejor       24.471     46.698     26.826     +14.326   114,6%
  media                                17.810      +5.310    42,5%

QUÉ CUESTA Y QUÉ LA ROMPE
  60% en bolsa         16.635 € de media ( -1.176 €), garantía  86,9% -> no cumple
  todo en efectivo     13.463 € de media ( -4.348 €), garantía 100,0% -> cumple
  tu cartera           17.810 € de media, garantía  86,0% -> NO cumple

SIGUIENTE PASO
  1. python cartera.py --modo rebalanceo --init-estado --desde-cero
  2. pon tus participaciones y VL reales en salida/estado.json
  3. cada mes: python cartera.py --modo rebalanceo --forzar

Resultados en salida/: informe.md, resultado.json, 2 gráficos,
balanceos.csv. Detalle técnico: --detalle
```

## Garantía por horizonte

| años | capital aportado | P(no perder) | percentil 10 |
|---|---|---|---|
| 1 | 1.700 € | 68,5% | 1.508 € |
| 2 | 2.900 € | 73,1% | 2.598 € |
| 3 | 4.100 € | 76,4% | 3.636 € |
| 5 | 6.500 € | 79,5% | 5.789 € |
| 10 | 12.500 € | 86,0% | 11.707 € |

## Balanceos

- Traspasos esperados: **0,16 al año**. El resto de meses basta con meter la aportación, sin vender nada.
- Importe medio traspasado: **93 € al año**.
- Traspaso entre fondos en España: no tributa ni cuesta.
- Detalle mes a mes en `balanceos.csv`.

## Ventanas reales de la historia

Cada ventana de 10 años que cabe en los datos, empezando un mes más tarde cada vez: **81 ventanas**.

- No se perdió dinero en **100,0%** de ellas.
- Mediana: 18.294 €. Mejor: 20.650 €.
- Peor: **15.513 €** (2010-02 → 2020-03), sobre 12.500 € aportados.
- Detalle en `ventanas_reales.csv`.

## Resultado por deciles a 10 años

Cada fila es el 10% de los 30.000 escenarios, ordenados de peor a mejor. Sobre 12.500 € aportados.

| decil | desde | hasta | mediana | beneficio | % |
|---|---|---|---|---|---|
| 1 (peor) | 4.880 € | 11.707 € | 10.383 € | -2.117 € | -16,9% |
| 2 | 11.707 € | 13.461 € | 12.674 € | +174 € | 1,4% |
| 3 | 13.461 € | 14.853 € | 14.182 € | +1.682 € | 13,5% |
| 4 | 14.853 € | 16.119 € | 15.507 € | +3.007 € | 24,1% |
| 5 | 16.119 € | 17.389 € | 16.775 € | +4.275 € | 34,2% |
| 6 | 17.389 € | 18.677 € | 18.004 € | +5.504 € | 44,0% |
| 7 | 18.677 € | 20.087 € | 19.351 € | +6.851 € | 54,8% |
| 8 | 20.087 € | 21.870 € | 20.926 € | +8.426 € | 67,4% |
| 9 | 21.870 € | 24.471 € | 22.983 € | +10.483 € | 83,9% |
| 10 (mejor) | 24.471 € | 46.698 € | 26.826 € | +14.326 € | 114,6% |

![Deciles](deciles.png)

## Proyección mes a mes

| año | aportado | P10 | mediana | P90 |
|---|---|---|---|---|
| 0 | 500 € | 500 € | 500 € | 500 € |
| 1 | 1.700 € | 1.508 € | 1.803 € | 2.008 € |
| 2 | 2.900 € | 2.598 € | 3.179 € | 3.613 € |
| 3 | 4.100 € | 3.636 € | 4.621 € | 5.466 € |
| 4 | 5.300 € | 4.694 € | 6.149 € | 7.486 € |
| 5 | 6.500 € | 5.789 € | 7.772 € | 9.734 € |
| 6 | 7.700 € | 6.941 € | 9.487 € | 12.210 € |
| 7 | 8.900 € | 8.063 € | 11.317 € | 14.889 € |
| 8 | 10.100 € | 9.250 € | 13.216 € | 17.838 € |
| 9 | 11.300 € | 10.456 € | 15.240 € | 21.009 € |
| 10 | 12.500 € | 11.707 € | 17.389 € | 24.471 € |

![Proyección](proyeccion.png)

## Gráficos

![Cartera inicial](cartera_inicial.png)

![Distribución a 10 años](distribucion_final.png)

## Cómo se ha calculado

- Ventana: 2008-01-03 → 2024-12-31 (15 bloques anuales independientes, 30,000 escenarios).
- Restricción: no perder el capital comprometido en al menos 90% de los escenarios a 120 meses, con 1 pp de margen.
- Objetivo: maximizar el valor esperado dentro de lo que cumple.

## Límites de este informe

- 15 bloques anuales es poco para estimar una cola: el resultado es indicativo, no una promesa.
- Los activos por defecto son proxies en USD convertidos a EUR; el riesgo divisa pesa más que el bono a tres años.
- Los costes son los del registro; tu plataforma puede cobrar otros.
- No es asesoramiento financiero.
