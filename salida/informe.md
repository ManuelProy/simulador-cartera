# Informe de cartera — 2026-11-29

```
==============================================================================
DECISIÓN — 13.900 € comprometidos (1.000 de inicio + 12.900 en aportaciones)
==============================================================================
     11.698 €    84,2%   MSCI World
      1.915 €    13,8%   Credito corporativo IG
        287 €     2,1%   Monetario o cuenta remunerada

  Renta variable 84,2%   |   renta fija y efectivo 15,8%

GARANTÍA
  91,5% de los escenarios no pierden dinero a 10 años. Exiges 90%.
  1 de cada 12 acaba por debajo de lo aportado; el 10% peor termina en 14.320 € (+420 €).
  En las 132 ventanas reales de 10 años de la historia, se perdió dinero en 0,8% y la peor (2004-03 → 2014-04) acabó en 17.972 €.

QUÉ CUESTA Y QUÉ LA ROMPE
  60% en bolsa         20.210 € de media (   -939 €), garantía  95,0% -> cumple
  todo en efectivo     15.073 € de media ( -6.077 €), garantía 100,0% -> cumple
  la cartera elegida   21.149 € de media, garantía  91,5% -> cumple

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
| 1 | 3.100 € | 75,0% | 3.044 € |
| 2 | 4.300 € | 81,6% | 4.109 € |
| 3 | 5.500 € | 84,6% | 5.151 € |
| 5 | 7.900 € | 85,8% | 7.405 € |
| 10 | 13.900 € | 91,5% | 14.320 € |

## Balanceos

- Traspasos esperados: **0,13 al año**. El resto de meses basta con meter la aportación, sin vender nada.
- Importe medio traspasado: **89 € al año**.
- Traspaso entre fondos en España: no tributa ni cuesta.
- Detalle mes a mes en `balanceos.csv`.

## Ventanas reales de la historia

Cada ventana de 10 años que cabe en los datos, empezando un mes más tarde cada vez: **132 ventanas**.

- No se perdió dinero en **99,2%** de ellas.
- Mediana: nan €. Mejor: nan €.
- Peor: **17.972 €** (2004-03 → 2014-04), sobre 13.900 € aportados.
- Detalle en `ventanas_reales.csv`.

## Gráficos

![Cartera inicial](cartera_inicial.png)

![Distribución a 10 años](distribucion_final.png)

## Cómo se ha calculado

- Ventana: 2003-12-02 → 2024-12-31 (19 bloques anuales independientes, 30,000 escenarios).
- Restricción: no perder el capital comprometido en al menos 90% de los escenarios a 120 meses, con 1 pp de margen.
- Objetivo: maximizar el valor esperado dentro de lo que cumple.

## Límites de este informe

- 19 bloques anuales es poco para estimar una cola: el resultado es indicativo, no una promesa.
- Los activos por defecto son proxies en USD convertidos a EUR; el riesgo divisa pesa más que el bono a tres años.
- Los costes son los del registro; tu plataforma puede cobrar otros.
- No es asesoramiento financiero.
