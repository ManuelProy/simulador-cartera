# 1. OBJECTIVE

Pasar `simulador.py` de un modelo de **2 clases (RF / RV)** a un modelo **multi-activo**: N fondos
indexados de renta variable y M fondos de renta fija (gobierno euro, corporativo IG, high yield,
ligado a inflación, corto plazo...), manteniendo intacta la lógica actual que ya funciona (DCA con
aportaciones variables, block bootstrap histórico, doble restricción P10 + CVaR 5%, compras sin
ventas y traspasos internos por banda de desviación).

Objetivo operativo: que el script devuelva, por cada fondo, el peso objetivo y la instrucción de
compra/traspaso de cada periodo, con la misma disciplina de riesgo que hoy aplica a solo dos clases.

Segundo objetivo (revisión mensual): el modelo se revisará **mes a mes** y en cada revisión debe
emitir un **output de rebalanceo ejecutable** — qué fondo comprar, qué traspasar y por cuánto,
partiendo del estado real de la cartera de ese mes, o "sin acción" si todo está dentro de banda.
Eso exige separar la *política objetivo* (se recalcula de vez en cuando) de la *ejecución mensual*
(aritmética pura sobre el estado real, sin re-simular 10.000 escenarios cada mes).

# 2. CONTEXT SUMMARY

**Qué hay hoy** (`simulador.py`, ~370 líneas, un solo archivo generado desde Colab):

| Bloque | Líneas | Estado |
|---|---|---|
| Estado inicial y aportaciones | 25-56 | Solo `V_rf_actual`, `V_rv_actual`, dict `aportaciones` |
| Gastos por clase (TER, custodia, rotación) | 58-87 | `ter`, `comision_custodia`, `coste_op`, `rotacion_est`, `arrastre_fiscal` con claves `'RF'`/`'RV'` |
| Renta fija paramétrica | 89-100 | Un único `duracion_rf` escalar y `retorno_rf(y_t, y_next)` con una sola serie de tipos |
| Descarga de datos | 102-139 | `^GSPC` (RV) y `^FVX` (5y USA), `auto_adjust=True`, intersección de fechas |
| Block bootstrap | 141-179 | Remuestrea bloques de 252 días; devuelve retornos RV + pares de tipos RF |
| Gestión del periodo | 181-246 | `gestionar_periodo(V_rf, V_rv, ap, w_rf, w_rv)`: aportación y traspaso binario |
| Simulación | 254-282 | `simular(w_rv, scenario)` con dos saldos |
| Frontera eficiente | 284-310 | `w_grid = np.linspace(0, 1, 21)` → **una sola dimensión** |
| Optimización P10 + CVaR | 312-361 | Selección por máxima `E[V]` dentro del conjunto factible |
| Diagnóstico por regímenes | 363-398 | Recalcula w_opt en 3 sub-periodos |
| Instrucciones / gráfico / sensibilidad | 197-370 | Tabla de 2 columnas, gráfico con `w_RV` en el eje X, sensibilidad al suelo CVaR |

## Qué falta hoy para varios fondos indexados + varios de renta fija

**A. Todo el modelo está cableado a dos activos.** No es un problema de "añadir tickers": los
nombres `V_rf`/`V_rv`, las claves `'RF'`/`'RV'`, `gestionar_periodo`, `simular`, `w_grid` y el eje X
del gráfico son binarios. Sin un registro de activos y un motor vectorizado no hay forma de meter un
tercer fondo sin duplicar código.

**B. No hay registro de instrumentos.** Falta por fondo: ISIN/ticker, clase, TER real, custodia,
moneda, si es **cubierto a EUR o no**, duración y convexidad (RF), aportación mínima, y límites de
peso (`w_min`/`w_max`, p. ej. "emergentes ≤ 10%", "RV total entre 60% y 90%").

**C. La renta fija se modela con UN solo tipo de interés a 5 años en USD (`^FVX`).** Para "varios
tipos de renta fija" hacen falta drivers distintos, no un escalar:
- gobierno euro (curva Bund) → nivel de tipos,
- corporativo IG → nivel + **spread de crédito**,
- high yield → nivel + spread + pérdidas esperadas por impago,
- ligado a inflación → tipos reales + breakeven,
- monetario/corto plazo → tipo a corto plazo (€STR/BCE).
Con el código actual, meter un fondo de HY o un ligado a inflación usando `^FVX` daría un número
plausible y **falso**.

**D. No hay gestión de divisa.** `^GSPC` está en USD: hoy ya se mezcla riesgo EUR/USA sin decirlo.
Al añadir MSCI World, S&P 500 y emergentes el sesgo de divisa domina la decisión de pesos. Hay que
elegir explícitamente: clases cubiertas a EUR, o serie `EURUSD=X` y conversión, o asumir el riesgo
y documentarlo.

**E. Cobertura histórica insuficiente para clases nuevas.** Los ETFs UCITS europeos (IWDA, AGGH,
IEAC, HY...) suelen empezar entre 2009 y 2019. Con ventana 2000-2025 y bloques disjuntos de 252
días, un activo que empiece en 2019 deja ~6 bloques y **el diagnóstico por regímenes (2000-2010)
se cae**. Falta decidir: proxys de índice con historia larga vs. ventana corta real.

**F. El bootstrap debe preservar correlaciones entre TODOS los activos.** Hoy remuestrea la misma
fecha para RV y RF, lo cual es correcto, pero devuelve estructuras ad hoc para 2 series. Con N
activos hay que remuestrear un **bloque de fechas común** y devolver una matriz `(n_sims,
n_periodos, N)`; si no, se rompe la correlación cruzada y la cola se estrecha artificialmente.

**G. La optimización es 1-D.** `np.linspace(0,1,21)` no existe en un simplex de 6-8 dimensiones.
Falta: espacio de pesos (Dirichlet con restricciones por activo, o `scipy.optimize` con SLSQP),
reporte del conjunto factible en varias dimensiones, y una regla de selección (máx `E[V]` vs.
minimax regret, que hoy solo se usa en el diagnóstico por sub-periodos).

**H. El rebalanceo no está generalizado.** `gestionar_periodo` reparte entre dos déficits y ejecuta
un traspaso único. Con N activos hace falta: reparto de la aportación por déficit ("water-filling"),
neteado de sobre/infra-ponderados, bandas por activo, y mínimo de compra por fondo.

**I. Rendimiento.** 20k carteras × 10k escenarios × 12 periodos × 8 activos ≈ 2·10^10 operaciones.
Hay que separar la búsqueda (menos carteras y menos sims) del cálculo final del ganador, y vectorizar
por `numpy` o el script no termina.

**J. Restricciones mal calibradas para el nuevo universo.** `P10_FLOOR_FRAC = 1.00` exige que el P10
final ≥ 100% de lo comprometido. Con 18.000 € iniciales y 300 € aportados, eso empuja la solución
hacia renta fija de alta calidad; al añadir más clases el conjunto factible puede quedar vacío o
degenerar en una sola cartera. Hay que revisarlo (nominal vs. real, o suelo relativo a una cartera
solo-RF) antes de interpretar los pesos.

**K. Informes y validación binarios.** Tabla `df_receta` con `Comprar_RF`/`Comprar_RV`, gráfico con
`w_RV` en el eje X, "ACCIÓN INMEDIATA" con dos líneas, y sensibilidad que imprime un único `w_RV`.
Falta el desglose por fondo (compras y traspasos por ISIN), visualización multipeso (scatter de
carteras, barras de pesos, contribución al riesgo, tornado por activo) y tests de invariantes
(conservación de capital, no negativos, suma de pesos = 1, reproducibilidad por semilla,
equivalencia con el caso N=2 actual como test de regresión).

**L. El modelo es anual, no mensual.** `n_periodos = 12` con `block_size = 252` significa **12
periodos de un año** (horizonte de 12 años), no 12 meses. Además `block_bootstrap` colapsa cada
bloque en UN retorno anual (`np.prod(1+rv)-1`, líneas 173-174): la trayectoria intramensual se
pierde. Para revisar mes a mes hay que (a) medir el periodo en meses y (b) recorrer el bloque mes a
mes en lugar de colapsarlo, o el rebalanceo mensual se simula sobre un solo salto al año.

**M. No existe estado de cartera persistido ni "output de rebalanceo".** Todo vive en variables del
script (`V_rf_actual`, `V_rv_actual`) y la salida es una tabla histórica completa, no una lista de
órdenes para este mes. Falta: fichero de estado (participaciones, VL, valor, aportación del mes),
fichero de política (pesos objetivo + bandas + fecha de cálculo) y un comando que emita las
operaciones del mes con importes, mínimo por operación, coste estimado y registro histórico.

**N. Sin protección contra churn mensual.** Si cada mes se re-optimizan los pesos con un bootstrap
nuevo, los objetivos saltan con el muestreo y el "traspaso solo si supera banda" se dispara todas
las semanas. Falta fijar la política con una frecuencia propia (p. ej. trimestral/anual o cuando
cambien las restricciones), guardarla con fecha y hash de parámetros, y que la revisión mensual
**ejecute** esa política sin recalcularla.

**O. Detalles operativos de la ejecución mensual.** Fecha de corte y desfase de liquidación (la
aportación de mes M entra con VL de M+1; los traspasos entre gestoras tardan 1-3 días fuera de
mercado), mínimo por fondo, redondeo a euros/participaciones y traspasos parciales vs. totales. Hoy
solo existe `COSTE_TRASPASO` como número suelto.

**Restricciones del entorno:** numpy/pandas/yfinance/matplotlib; sin framework de tests (habría que
añadir `pytest` o asserts ejecutables); el archivo es un `.py` derivado de un notebook de Colab, así
que conviene mantenerlo ejecutable de arriba abajo.

# 3. APPROACH OVERVIEW

**Estrategia: registro de activos + motor vectorizado + optimización sobre símplex, conservando la
filosofía del script actual** (nada de mean-variance clásico; se mantiene el bootstrap histórico y la
doble restricción de cola).

Ejes de diseño:

1. **Configuración declarativa.** Una lista `ACTIVOS` de dicts (o `dataclass`) que sustituye a todos
   los diccionarios con claves `'RF'`/`'RV'`. Añadir un fondo = añadir una entrada. El resto del
   código recorre esa lista.
2. **Un único origen de datos por activo, dos modos:** `modo='precio'`(retorno total del ETF/fondo,
   block bootstrap directo) y `modo='tipos'` (renta fija paramétrica: duración + convexidad + serie
   de tipos/spread). Así los fondos de RV y los de RF sin serie fiable usan datos reales, y los de RF
   con modelo claro (gobierno euro, corto plazo) conservan la interpretabilidad de hoy.
3. **Bootstrap común entre activos:** un índice de bloques de fechas compartido → matriz
   `(n_sims, n_periodos, N)` de retornos y, aparte, los pares `(y_t, y_next)` por fondo RF paramétrico.
4. **Optimización en dos etapas:** búsqueda amplia (Dirichlet restringido o grid de 5% con filtro,
   `n_sims` reducidas) → refinamiento local alrededor del ganador con las `n_sims` completas. Misma
   doble restricción P10 + CVaR 5% y misma regla de selección (máx `E[V]`, con minimax regret por
   regímenes como criterio de robustez).
5. **Rebalanceo generalizado:** aportación por déficit + traspasos netos por banda, devolviendo una
   matriz de operaciones por fondo; la tabla de instrucciones pasa a una fila por periodo y una
   columna por fondo.
6. **Compatibilidad:** el caso N=2 debe reproducir (con tolerancia) los resultados actuales; eso
   valida el refactor.
7. **Dos horizontes temporales distintos, explícitos:** `POLITICA` (pesos objetivo, se calcula con el
   bootstrap y horizonte largo, en un `.json` con fecha) y `EJECUCION` (mensual, aritmética sobre el
   estado real). La revisión mensual **lee** la política, nunca la recalcula.
8. **Dos modos de ejecución en el mismo archivo** (o dos scripts que comparten el registro de
   activos y el motor de órdenes):
   - `--modo planificar` → simulación multi-activo + optimización + escritura de `politica.json`.
   - `--modo rebalanceo` → lee `estado.json` + `politica.json`, imprime la tabla de deriva y las
     órdenes del mes, y hace append a `historial.csv`. Es rápido (sin simulación).
9. **Periodo mensual de verdad:** `PERIODO = 'M'`, `n_periodos` en meses (p. ej. 60 = 5 años,
   120 = 10 años), bloques de 252 días recorridos **mes a mes** (21 sesiones) para no perder la
   trayectoria intramensual; gastos, cupón y variación de tipos prorrateados a 1/12.

Alternativas descartadas y por qué:
- *Media-varianza con matriz de covarianzas*: ignora colas y regímenes, que es justo lo que el script
  actual mide. Se puede añadir como contraste, no como motor.
- *Un solo `modo='precio'` para todo*: simple, pero pierde la sensibilidad a tipos y la posibilidad de
  estresar duración, que es el valor diferencial de la sección 3 actual.
- *Ampliar a mano con `V_rv1`, `V_rv2`...*: inviable a partir de 3 activos.
- *Recalcular la política en cada revisión mensual*: es lo más simple de programar y lo peor de
  operar: objetivos inestables, traspasos constantes y decisiones que dependen de la semilla del
  bootstrap de ese mes.

# 4. IMPLEMENTATION STEPS

## Fase 0 — Registro de activos y decisiones

**Paso 1. Definir el registro `ACTIVOS`.**
- *Goal:* eliminar el cableado binario y tener una sola fuente de verdad por fondo.
- *Method:* crear una lista de dicts con las claves: `id`, `nombre`, `clase` (`'RV'`/`'RF'`),
  `modo` (`'precio'`/`'tipos'`), `ticker`, `isin` (informativo), `moneda`, `cobertura_fx`
  (`'EUR'`/`'sin_cobertura'`), `ter`, `custodia`, `coste_op`, `rotacion`, `arrastre_fiscal`,
  `duracion`, `convexidad` (solo RF), `w_min`, `w_max`, `ap_min`. Derivar `gastos_anuales` por `id`
  con la misma fórmula de la línea 84.
- *Reference:* sustituye líneas 30-31, 62-87, 92-100.
- *Decisión pendiente:* composición concreta y nº de fondos (ver preguntas al final).

**Paso 2. Vectorizar saldos y pesos.**
- *Goal:* que todo el motor hable de `V` (vector), `w` (vector suma 1), no de pares.
- *Method:* `V = np.array([...])` en el orden de `ACTIVOS`; helpers `idx('RV_WORLD')` para evitar
  índices mágicos; validar `w.sum() == 1` y `w_min <= w <= w_max`.
- *Reference:* líneas 25-31 y 44-45.

## Fase 1 — Datos y escenarios

**Paso 3. Descarga multi-activo con guardas por activo.**
- *Goal:* una matriz de retornos alineada y validada.
- *Method:* generalizar `_download_single` a `_descargar(activo)`; para `modo='precio'` calcular
  retornos simples diarios; para `modo='tipos'` devolver la serie de tipos en escala decimal; unir
  todo por **intersección de fechas**; extender la guardia de escala (líneas 127-132) a cada activo
  (p. ej. `|r| < 0.5` diario, tipos en `(0, 0.20)`) y avisar si un activo pierde > 20% de las fechas.
- *Reference:* líneas 102-139.

**Paso 4. Series de tipos/spreads de renta fija (si se mantiene `modo='tipos'`).**
- *Goal:* tener un driver por segmento de RF.
- *Method:* definir qué serie alimenta cada fondo: Bund 10y / 5y (gobierno euro), €STR o letra a 3-6
  meses (monetario), y un diferencial de crédito IG/HY (índice ICE BofA vía FRED o proxy ETF de
  spread si no hay acceso). Documentar en el propio dict del activo qué serie usa y su duración.
- *Reference:* sustituye `TICKER_RF`, `duracion_rf`, `convexidad_rf`, `retorno_rf` (líneas 92-100,
  114-117).
- *Nota:* si no hay fuente fiable de spreads, la alternativa es `modo='precio'` para IG/HY/ligados y
  dejar `modo='tipos'` solo en gobierno euro y monetario.

**Paso 5. Block bootstrap con bloque de fechas común y paso mensual.**
- *Goal:* preservar correlaciones entre todos los activos, conservar la dependencia anual y poder
  rebalancear **cada mes** dentro del escenario.
- *Method:* muestrear índices de bloque una vez por simulación y aplicar el **mismo** slice a todas
  las series; en vez de colapsar cada bloque en un retorno anual (`np.prod(1+rv)-1`), concatenar los
  bloques y **trocear en meses de ~21 sesiones**, devolviendo `retornos: (n_sims, n_periodos, N)`
  (retorno de cada mes) y `tipos: (n_sims, n_periodos+1, n_RF)` (nivel de tipos al inicio de cada
  mes, para poder calcular Δy mensual). Mantener el rechazo de solapamiento (líneas 148-153) y
  documentar que el número de bloques independientes no cambia: solo cambia la resolución.
- *Reference:* `block_bootstrap` (líneas 144-179), consumido en 287-288 y 383-385; constante
  `n_periodos` (línea 33).

## Fase 2 — Gestión de cartera con N activos

**Paso 6. `gestionar_periodo` generalizado.**
- *Goal:* repartir aportaciones sin vender y reequilibrar por bandas, con cualquier nº de fondos.
- *Method:* (a) calcular déficit `max(0, w_i·(V_tot+ap) − V_i)`, normalizar y repartir la aportación
  por déficit, con el remanente prorrateado a `w`; (b) calcular sobre/infra-ponderados, ejecutar
  traspasos **netos** solo para los activos con `|V_i/V_tot − w_i| > banda_i`, aplicando
  `coste_traspaso`; (c) respetar `ap_min` (si el importe es menor, acumular y avisar); (d) devolver
  matrices `compras`, `traspasos` y `V` garantizando `V >= 0`.
- *Reference:* líneas 181-246.

**Paso 7. `simular` vectorizado y mensual.**
- *Goal:* calcular la trayectoria de una cartera mes a mes para todos los escenarios a la vez.
- *Method:* vectorizar sobre `n_sims` (bucles solo en `n_periodos` y en activos); gastos mensuales
  `g_i/12`; cupón de RF `y_t/12 − D_i·Δy + ½·C_i·Δy²` con Δy mensual (hoy la fórmula de la línea 100
  es un retorno a un año: hay que prorratear el carry y usar el Δy del mes); `_crecer` como guardia
  (líneas 254-264). Verificar que la mediana de `V_final` a 12 meses es coherente con el resultado
  anual de la versión actual (mismo orden de magnitud).
- *Reference:* `simular` (líneas 267-282) y `retorno_rf` (líneas 97-100).

## Fase 3 — Optimización

**Paso 8. Espacio de pesos y estadísticos de riesgo.**
- *Goal:* evaluar muchas carteras con la doble restricción.
- *Method:* generar carteras con Dirichlet + filtro `w_min/w_max` + renormalización (o grid 5% para
  N≤5); evaluar `E[V]`, `P10`, `P50`, `P90`, `Min`, `CVaR5` con la misma definición actual
  (`k5 = max(1, round(0.05·n_sims))`, línea 300). Dos etapas: exploración con `n_sims` reducidas
  (~1.000-2.000) y ~2.000 carteras, y recálculo del ganador y de los finalistas con `n_sims`
  completas. Ojo: al pasar a periodos mensuales el coste se multiplica por `n_periodos/12` (5 años =
  60 periodos → 5× más caro con el mismo `n_sims`); si no cabe en tiempo, reducir carteras y sims de
  exploración antes que el horizonte.
- *Reference:* líneas 284-310 y 312-317.

**Paso 9. Selección y robustez.**
- *Goal:* elegir cartera dentro del conjunto factible y medir cuánto depende del supuesto.
- *Method:* replicar la lógica actual (máx `E[V]` sujeto a `P10 ≥ suelo_p10` y `CVaR5 ≥
  suelo_cola`), más: cartera "central" del conjunto factible (mediana por peso), minimax regret
  calculado **por cartera** sobre los tres regímenes (hoy solo por `w`), y sensibilidad al suelo CVaR
  expresada como peso total de RV y peso por fondo.
- *Reference:* líneas 319-361, 363-398, 352-369.

**Paso 10. Recalibrar las restricciones y fijar la cadencia de la política.**
- *Goal:* que el conjunto factible no colapse y que la política no cambie cada mes.
- *Method:* comparar `P10_FLOOR_FRAC`/`TAIL_FLOOR_FRAC` (líneas 47-52) contra una cartera 100% RF y
  contra una cartera 60/40; decidir si el suelo es nominal, real (descontando inflación) o relativo
  ("CVaR ≥ 95% de la cartera solo-RF"). Añadir `FREC_POLITICA` (p. ej. `'A'` o `'T'`) y
  `UMBRAL_RECALCULO`: `--modo planificar` solo reescribe `politica.json` si ha vencido la cadencia,
  si cambian las restricciones o si `--forzar`. Si no cambia, se conserva la política anterior y los
  pesos no se mueven por ruido de bootstrap.
- *Reference:* líneas 47-52 y 312-361.

## Fase 4 — Revisión mensual y motor de rebalanceo

**Paso 11. Ficheros de estado y de política.**
- *Goal:* que la revisión mensual parta de la cartera real y de una política estable y versionada.
- *Method:* `estado.json` con `fecha`, `aportacion_mes` y, por fondo, `{participaciones, vl, valor,
  ap_min}` (el valor puede calcularse como participaciones × VL o venir del bróker); `politica.json`
  con `fecha_calculo`, `hash_parametros`, `pesos_objetivo`, `bandas` por fondo, suelos y
  `w_min/w_max`. Al cargar, validar: suma de pesos = 1, mismos fondos en estado y política, política
  no caducada según `FREC_POLITICA`, y avisar si el estado tiene fondos que no están en la política.
- *Reference:* sustituye `V_rf_actual`/`V_rv_actual` (líneas 30-31) y el `ter` implícito por clase
  (líneas 62-65).

**Paso 12. `--modo rebalanceo`: tabla de deriva + órdenes del mes.**
- *Goal:* producir el output que se ejecuta en la app del banco, sin simular escenarios.
- *Method:* cargar estado y política; calcular `V_total`, peso actual por fondo, desviación en pp y
  estado (`OK` / `REBALANCEAR`); reutilizar `gestionar_periodo` (Paso 6) para repartir la aportación
  por déficit y calcular traspasos netos solo en los fondos fuera de banda; convertir importes a
  participaciones estimadas (importe / VL); aplicar `ap_min`, redondeo y `coste_traspaso`; imprimir:
  1. Tabla de deriva: `fondo | valor | peso actual | peso objetivo | desviación (pp) | banda | estado`.
  2. Tabla de órdenes: `fondo | operación (APORTAR / TRASPASAR_DESDE / TRASPASAR_A) | importe |
     participaciones | VL`.
  3. Resumen: nº de órdenes, importe movido, coste estimado, aviso de desfase de liquidación
     (`DIAS_LIQUIDACION`, la aportación de mes M entra con VL de M+1) y recordatorio de que el
     traspaso entre fondos en España no tributa.
  Si no hay desviaciones fuera de banda y no hay aportación, la salida es explícita: "SIN ACCIÓN".
- *Reference:* reutiliza líneas 181-246; sustituye "ACCIÓN INMEDIATA" (líneas 279-290).

**Paso 13. Persistencia, idempotencia e historial.**
- *Goal:* que repetir la revisión no duplique órdenes y que haya trazabilidad mes a mes.
- *Method:* append a `historial.csv` (fecha, política usada, pesos antes, órdenes emitidas, pesos
  después estimados, estado `pendiente`/`ejecutado`); si ya existe una entrada `pendiente` para el
  mismo mes, avisar y no reemitir salvo `--forzar`; `--cerrar` marca el mes como ejecutado con los
  valores reales del mes siguiente y registra la deriva residual; validar que la suma de compras del
  mes = aportación del mes y que ningún traspaso deja un saldo negativo.
- *Reference:* nuevo; la columna `Año` de `df_receta` (línea 221) pasa a `Fecha`.

## Fase 5 — Informes

**Paso 14. Tabla de instrucciones por fondo del plan.**
- *Goal:* que la salida del modo planificación sea ejecutable con la app del banco.
- *Method:* `df_receta` con una fila por **mes** y columnas: `Fecha`, `Aportación`, `Comprar_<id>` por fondo,
  `Traspaso_<origen>→<destino>` agregados por par con importe > 0, `V_<id>_final`, `RV_total`,
  `RF_total`. Mantener el escenario mediano como caso base (líneas 200-232).
- *Reference:* líneas 197-240.

**Paso 15. Visualización multipeso.**
- *Goal:* sustituir el gráfico 1-D, que ya no tiene sentido.
- *Method:* (a) scatter de carteras evaluadas (CVaR5 vs `E[V]`) con el conjunto factible resaltado y
  la cartera elegida marcada; (b) barras horizontales de pesos objetivo por fondo con banda
  `w_min/w_max`; (c) contribución al riesgo por fondo (volatilidad del periodo × peso); (d) tornado
  de sensibilidad: cuánto cambia cada peso al mover el suelo de cola de 50% a 85%; (e) en modo
  rebalanceo, barras de deriva actual vs. banda por fondo (lo que se mira cada mes).
- *Reference:* `graficar_resultados_riesgo` (líneas 297-350) y sección 15 (352-369).

**Paso 16. Resumen de decisión y acción inmediata.**
- *Goal:* mantener el bloque de conclusiones, ahora por fondo y con la orden del mes.
- *Method:* conservar el texto de líneas 259-290 añadiendo desglose por `id`, totales RV/RF, aviso
  explícito si algún peso toca su `w_min/w_max` (restricción activa) y, en modo rebalanceo, la lista
  de órdenes del mes + próxima fecha de revisión y de recálculo de política.

## Fase 6 — Cierre técnico

**Paso 17. Estructura del archivo y tests.**
- *Goal:* que el refactor sea verificable.
- *Method:* mantener el archivo único ejecutable (opcional: separar `assets.py`/`engine.py` solo si
  se prefiere); añadir un bloque `if __name__ == "__main__":` o función `main()` para poder importar
  sin ejecutar; añadir asserts de invariantes y un test de regresión N=2.
- *Reference:* todo el archivo.

# 5. TESTING AND VALIDATION

**Invariantes (asserts ejecutables al final del script):**
1. Suma de pesos = 1 ± 1e-9 y `w_min ≤ w_i ≤ w_max` para toda cartera evaluada.
2. Conservación de capital: `Σ V_final = V_inicial + Σ aportaciones + Σ retornos − Σ gastos −
   Σ costes de traspaso` (tolerancia 1e-6 relativa).
3. Ningún `V_i < 0` en ningún periodo ni escenario; `_crecer` no dispara la excepción de retorno
   imposible.
4. Compras por periodo = aportación del periodo (sin sobrantes huérfanos).
5. Reproducibilidad: dos ejecuciones con `seed=42` dan exactamente los mismos pesos y la misma tabla.

**Test de regresión N=2 (el más importante):** con `ACTIVOS = [RV=S&P500, RF=^FVX(dur 5)]` y los
mismos parámetros actuales, los pesos, `P10`, `CVaR5`, `E[V]` y la tabla de instrucciones deben
coincidir con la versión previa del script (tolerancia numérica por el cambio de vectorización). Si
no coincide, el refactor ha cambiado el modelo.

**Pruebas de datos:**
6. Activo con historia más corta que la ventana: el script debe avisar y decir cuántos bloques
   independientes quedan (misma idea que `bloques_disjuntos`, línea 249) en lugar de fallar en
   silencio o romper el diagnóstico por regímenes.
7. Cambio de escala en un ticker de tipos (4.23 vs 0.0423) → error explícito por activo.
8. Añadir/eliminar un fondo del registro sin tocar el resto del código (prueba de que el
   cableado binario ha desaparecido).

**Validación de resultados (lo que debe verse):**
9. El conjunto factible se describe con rangos por fondo (o "ninguno factible" con diagnóstico por
   activo), y si es vacío se explica qué restricción lo vacía.
10. La cartera elegida respeta los suelos P10 y CVaR 5% y su desglose de gastos anuales por fondo es
    coherente con el TER/custodia declarados.
11. La tabla de instrucciones cuadra: la suma de compras y traspasos de cada periodo deja los saldos
    finales que imprime el script, y la "ACCIÓN INMEDIATA (t=0)" coincide con la primera fila.
12. Sensibilidad: el peso total de RV y los pesos por fondo se mueven de forma monótona al endurecer
    el suelo de cola (si saltan de forma errática, la búsqueda de carteras es demasiado gruesa).

**Revisión mensual y rebalanceo:**
13. *Caso base sin deriva:* estado con los pesos exactamente en objetivo y aportación 0 → la salida
    debe ser "SIN ACCIÓN" con 0 órdenes.
14. *Caso con deriva:* un fondo +6 pp sobre objetivo con banda 5% → exactamente un traspaso desde ese
    fondo hacia el infra-ponderado, por el importe que devuelve el peso a objetivo (no ±6 pp de más).
15. *Idempotencia:* ejecutar el rebalanceo dos veces en el mismo mes con el mismo estado emite las
    mismas órdenes una sola vez (la segunda avisa de `pendiente`, salvo `--forzar`).
16. *Suma de órdenes:* las compras del mes suman exactamente `aportacion_mes` (tolerancia 0,01 €) y
    ningún traspaso deja un fondo con valor negativo ni por debajo de su `ap_min` sin aviso.
17. *Anti-churn:* con una serie de precios simulada de 24 meses y política fija, el número de meses
    con traspaso es ≤ 40% y el importe movido acumulado no supera ~3× la desviación inicial; si se
    recalcula la política cada mes, comparar y documentar la diferencia de rotación (debe ser peor).
18. *Coherencia mensual vs. anual:* 12 periodos mensuales simulados con los mismos bloques deben dar
    una mediana de valor final del mismo orden que el modelo anual equivalente (no un 20% distinto
    por doble aplicación de gastos o carry).
19. *Trazabilidad:* `historial.csv` contiene una fila por mes revisado, con la fecha de la política
    usada; no hay meses duplicados ni huecos sin justificar.
