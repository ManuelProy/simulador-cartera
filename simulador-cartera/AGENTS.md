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
