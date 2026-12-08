# Simulador de cartera DCA

**Cuánto puedes acabar teniendo aportando lo mismo cada mes, con qué probabilidad
y dentro de qué rango.** Un simulador de aportaciones periódicas sobre fondos
indexados que responde con números: 30.000 escenarios, bootstrap por bloques
sobre la historia real y una tabla de deciles del peor al mejor caso.

[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-2f855a.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab.svg)](https://www.python.org/)
[![Proyección](https://github.com/ManuelProy/simulador-cartera/actions/workflows/proyeccion.yml/badge.svg)](https://github.com/ManuelProy/simulador-cartera/actions/workflows/proyeccion.yml)

![Proyección mes a mes de la cartera](salida/proyeccion.png)

## Qué hace

- **Simula aportaciones mensuales** a una cartera de fondos con los pesos que
  fijas tú, no los que decide un algoritmo que cambia de opinión.
- **Devuelve intervalos, no promesas.** Diez deciles del resultado a diez años,
  del 10 % más desfavorable al 10 % más favorable, con el beneficio sobre lo
  aportado.
- **Comprueba una garantía explícita.** Le dices «quiero un 90 % de probabilidad
  de no perder a diez años» y el programa responde si tu cartera lo cumple y
  cuánto le falta.
- **Da las órdenes del mes.** Rebalanceo por bandas: qué fondo comprar, por cuánto
  y sin vender cuando no hace falta.

## Mis números

Esta no es una cartera de ejemplo: es la mía, con lo que tengo invertido y lo que
aporto. 75 % MSCI World · 25 % renta fija corta en euros · 500 € iniciales ·
100 €/mes · 10 años · 30.000 escenarios.

Está aquí porque una proyección sin cifras reales no se puede comprobar. Si los
números fueran inventados, el ejercicio no valdría nada.

| decil | desde | hasta | mediana | beneficio |
|---|---|---|---|---|
| 1 (peor) | 4.880 € | 11.707 € | 10.383 € | −2.117 € |
| 2 | 11.707 € | 13.461 € | 12.674 € | +174 € |
| 3 | 13.461 € | 14.853 € | 14.182 € | +1.682 € |
| 4 | 14.853 € | 16.119 € | 15.507 € | +3.007 € |
| 5 | 16.119 € | 17.389 € | 16.775 € | +4.275 € |
| 6 | 17.389 € | 18.677 € | 18.004 € | +5.504 € |
| 7 | 18.677 € | 20.087 € | 19.351 € | +6.851 € |
| 8 | 20.087 € | 21.870 € | 20.926 € | +8.426 € |
| 9 | 21.870 € | 24.471 € | 22.983 € | +10.483 € |
| 10 (mejor) | 24.471 € | 46.698 € | 26.826 € | +14.326 € |

Sobre 12.500 € aportados: mediana de 17.389 €, probabilidad de no perder el
86,0 % y un 10 % peor de los casos que termina 793 € por debajo de lo aportado.
La distribución es asimétrica: se pierde poco y se gana mucho, pero no siempre.

![Valor final por deciles](salida/deciles.png)

## Cómo funciona

1. **Datos reales.** Precios de Yahoo Finance, con conversión de divisa cuando
   el fondo no está en euros. Los fondos sin serie propia se simulan con un
   índice proxy de más historia, y la sustitución queda anotada en
   `entrada/activos.csv`.
2. **Bootstrap por bloques de un año.** Se remuestrean años completos, no meses
   sueltos, para conservar la autocorrelación y los episodios de crisis.
3. **30.000 escenarios** con la misma secuencia de aportaciones.
4. **Ventanas reales.** Además del bootstrap se recorre la historia con ventanas
   móviles de diez años: lo que de verdad ocurrió en 81 periodos distintos.
5. **Deciles.** El resultado se ordena y se corta en diez tramos iguales de
   probabilidad, con su mediana y el beneficio sobre lo aportado.
6. **Costes incluidos.** TER de cada fondo, custodia, gastos de operación y
   arrastre. La rotación se paga.

Detalle técnico en [docs/METODOLOGIA.md](docs/METODOLOGIA.md). El informe
completo, generado por el propio programa, está en
[salida/informe.md](salida/informe.md).

## Uso

```bash
pip install -r requirements.txt

python cartera.py                              # plan y órdenes del mes
python cartera.py --modo planificar            # recalcula si han cambiado los datos
python cartera.py --modo planificar --forzar   # recalcula siempre
python cartera.py --modo rebalanceo            # órdenes con tu cartera real
python cartera.py --validar                    # cobertura de datos por fondo
python cartera.py --test                       # 9 comprobaciones del motor
```

Lo que rellenas está en `entrada/`, explicado campo por campo en
[docs/MANUAL.md](docs/MANUAL.md). Lo que produce está en `salida/`: informe,
JSON con los resultados, curva de la cartera, distribución final, deciles,
proyección y balanceos.

### Pesos fijos

Si ya has decidido tu reparto, el programa deja de optimizar y solo evalúa:

```json
"pesos_fijos": {"RV_MUNDO": 0.75, "RF_IG": 0.25}
```

Te dice qué garantía tiene esa cartera y qué estás aceptando. Es el modo
recomendado: el óptimo matemático se mueve con cada detalle de la muestra.

## Estructura

```
├── cartera.py               motor: simulación, optimización, rebalanceo
├── simulador.py             versión original de dos clases, referencia de regresión
├── simulador_cartera.ipynb  cuaderno para ejecutar en Colab
├── entrada/                 lo que rellenas: activos, aportaciones, parámetros
├── salida/                  lo que produce: informe, gráficos, JSON
├── docs/                    manual de uso y metodología
├── herramientas/            utilidades de desarrollo
└── .github/workflows/       cálculo automático mensual
```

## Cálculo automático

El workflow ejecuta el plan el día 1 de cada mes, al cambiar algo en `entrada/` o
a mano desde la pestaña Actions. Deja el resultado en `salida/` y publica los
gráficos como artefacto descargable de la ejecución.

## Qué no hace

- **No predice el futuro.** Proyecta la historia hacia delante con sus mismos
  vicios; no anticipa lo que va a pasar.
- **No conoce tu situación fiscal.** Trata el traspaso entre fondos como no
  sujeto, que es lo correcto en España, pero no calcula IRPF ni retenciones.
- **No garantiza nada.** Una probabilidad del 86 % calculada sobre 2010-2024 no
  es una promesa sobre tu próxima década.
- **No es asesoramiento financiero.** Es una herramienta para entender qué
  implica una decisión, no una recomendación de inversión.

## Limitaciones conocidas

- La muestra empieza en 2000 para la bolsa y en 2008 para buena parte de la renta
  fija en euros. Son **dos o tres ventanas independientes de diez años**, no
  doscientas: la precisión de las colas es limitada.
- Cambiar solo el proxy de renta fija mueve la cartera entera: 84 %, 90 % y 24 %
  de bolsa con tres proxies parecidos. Está documentado en [AGENTS.md](AGENTS.md)
  y la conclusión operativa es no reoptimizar por el número.
- Yahoo Finance devuelve series corregidas por dividendos y con huecos. Las
  clases institucionales rara vez tienen serie propia.

## Licencia

MIT. Ver [LICENSE](LICENSE).
