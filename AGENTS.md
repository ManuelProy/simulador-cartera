# Simulador de cartera

Dos programas, un solo propósito: decidir cuánto va a cada fondo y qué operar cada mes.

- `simulador.py` — modelo binario RF/RV, año a año. Es el original y se conserva como
  **oráculo del test de regresión**. No se modifica.
- `cartera.py` — motor multi-activo (siete fondos), periodos mensuales, dos modos.

## Comandos

```bash
python cartera.py --modo planificar     # simula y escribe politica.json
python cartera.py --modo rebalanceo     # lee estado.json + politica.json, emite órdenes
python cartera.py --test                # 8 tests, incluida la regresión contra simulador.py
python cartera.py --test-rapido         # sin la regresión (no descarga ni reejecuta simulador.py)
python simulador.py                     # modelo original, ~10 s
```

Dependencias: `numpy pandas yfinance matplotlib`. En este entorno viven en `/tmp/.venv`.

## Lo que no es obvio

- `PERIODO = "M"` arriba del todo. Cambiarlo a `"A"` reproduce el modelo anual. El test de
  regresión lo hace en caliente sobreescribiendo los globales, por eso `bootstrap()` recibe
  `sesiones` y `sesiones_bloque` como argumentos explícitos en vez de leer la constante.
- `politica.json` se versiona; `estado.json` e `historial.csv` **no** (son posiciones reales,
  están en `.gitignore`). Para el primero que se ejecute: `--modo rebalanceo --init-estado`.
- La ventana común arranca en 2009-09 porque es donde empieza `IWDA.AS`. Consecuencia: 13
  bloques independientes en total y 4 por sub-periodo, que es demasiado poco para el
  diagnóstico por regímenes. El propio script lo avisa.
- Los suelos de riesgo (`P10_FLOOR_FRAC`, `TAIL_FLOOR_FRAC`) **no filtran** con horizonte de
  5 años: los 600 portfolios los pasan. El script lo dice en voz alta. Si se quieren usar
  como restricción, hay que subirlos o expresarlos relativo a una cartera 100% RF.
- `bootstrap()` devuelve las columnas en el orden del registro `ACTIVOS`, con la columna de
  los activos `modo='tipos'` presente pero vacía. Si se rompe esa alineación,
  `retorno_periodo` indexa mal sin dar error.

## Convenciones

Código y salidas en español, sin frameworks de test (asserts dentro de `run_tests`), un solo
fichero ejecutable pensado para pegarse en Colab.

## Objetivo y restricción (nov 2026)

- La restricción operativa es `P(V >= comprometido a HORIZONTE_GARANTIA) >= PROB_GARANTIA`.
  `_recorrer()` graba el total en los hitos, así que la garantía a 36 meses sale de las
  mismas trayectorias de 60 meses: no hay que simular dos veces.
- Si el conjunto factible es vacío NO se elige `max E[V]`: se elige `max P(garantía)` y
  se avisa con el máximo alcanzable. La selección usa `MARGEN_GARANTIA` para no escoger
  una cartera clavada en el 90,0% exacto.
- `_limites()`: los límites de clase son sobre el TOTAL de la clase. Bug histórico:
  `hi / nº_activos` metía topes del 25% a cada fondo de RF con los valores por defecto
  `(0,1)`, y el efectivo nunca podía pasar del 25%.
- Registro por defecto `ACTIVOS_LARGO` (2007-2024, 16 bloques, proxies USD convertidos).
  `ACTIVOS_EUR_CORTO` empieza en 2009 y no contiene ninguna crisis: no sirve para
  conclusiones de cola.
- `modo="fijo"` (+ campo `tasa`) modela efectivo sin serie de precios. Es el único activo
  que sostiene una garantía del 90% a 3 años, porque todo lo demás tiene duración o divisa.
- El notebook se regenera con `python cartera.py --notebook`. No editarlo a mano.

## Estado inicial (nov 2026)

- `simulador.py` arranca por defecto **sin nada invertido** (`--rf 0 --rv 0`); el
  estado histórico 9000/9000 hay que pasarlo explícito. El test de regresión lo
  hace así para seguir comparando contra el modelo original.
- En `cartera.py`, `V_INICIAL = 0` es válido: `gestionar_periodo` reparte la
  aportación cuando el total es cero, sin dividir por cero.
- `--init-estado --desde-cero` crea estado con 0 € y todo el capital como
  aportación del mes, que es el caso de la primera compra real.

## Ventanas reales (nov 2026)

- `ventanas_reales()` recorre la historia con paso mensual y evalúa la cartera
  con las fechas reales (`_escenario_ventana`), sin remuestreo. Es la única
  prueba que el bootstrap no puede dar.
- Discrepancia esperada: el bootstrap castiga (puede encadenar 2008 tras 2008) y
  las ventanas reales son optimistas (solapadas, dentro de un ciclo alcista).
  Las 132 ventanas de 10 años son en realidad ~6 independientes.
- Los tests NO deben leer entrada/parametros.json: `aplicar_parametros()` se llama
  al final de main(), después de --test, --rutas y --validar.

## El óptimo no es estable (nov 2026)

Cambiar solo el proxy de renta fija mueve la cartera entera, con los mismos datos
de entrada:

| proxy RF | pesos | garantía |
|---|---|---|
| LQD (USD, 8 años) | 84% RV / 14% RF / 2% efectivo | 91,7% |
| IEAC.AS (€ corp) | 90% RV / 8% RF / 2% efectivo | 99,9% |
| IBGS.AS (€ govt 1-3a) | 24% RV / 35% RF / 41% efectivo | 94,5% |

Dos bonos parecidos dan carteras opuestas. La causa es la muestra: 2010-2024 es
un mercado alcista de bonos y de bolsa, y las ventanas de 10 años se solapan
(~2 independientes). Conclusión operativa: no reoptimizar por el número. Los
pesos de LQD (84/14/2) son la configuración conservadora.
