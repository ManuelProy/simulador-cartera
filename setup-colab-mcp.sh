#!/usr/bin/env bash
# Configura el MCP oficial de Google Colab (googlecolab/colab-mcp) en un equipo local.
# Uso: bash setup-colab-mcp.sh [--check]
set -euo pipefail

REPO_URL="git+https://github.com/googlecolab/colab-mcp"
MCP_NAME="colab-mcp"

info() { printf '\033[1;34m==>\033[0m %s\n' "$1"; }
ok() { printf '\033[1;32m  ok\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m  !!\033[0m %s\n' "$1"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$1" >&2; exit 1; }

install_uv() {
  if command -v uvx >/dev/null 2>&1; then
    ok "uv ya instalado ($(uv --version 2>/dev/null | head -1))"
    return
  fi
  info "Instalando uv (requisito de colab-mcp)"
  if command -v pip3 >/dev/null 2>&1; then
    pip3 install --user uv >/dev/null || die "no pude instalar uv con pip3"
  elif command -v pip >/dev/null 2>&1; then
    pip install --user uv >/dev/null || die "no pude instalar uv con pip"
  else
    die "no encuentro pip. Instala uv a mano: https://docs.astral.sh/uv/getting-started/installation/"
  fi
  export PATH="$HOME/.local/bin:$PATH"
  command -v uvx >/dev/null 2>&1 || die "uv se instaló pero uvx no está en PATH. Añade ~/.local/bin a tu PATH."
  ok "uv instalado"
}

write_mcp_config() {
  local target=".mcp.json"
  if [ -f "$target" ]; then
    if grep -q "\"$MCP_NAME\"" "$target" 2>/dev/null; then
      ok "$target ya contiene $MCP_NAME"
      return
    fi
    warn "$target existe sin $MCP_NAME; no lo toco. Añade esta entrada a mano:"
    print_snippet
    return
  fi
  cat >"$target" <<JSON
{
  "mcpServers": {
    "$MCP_NAME": {
      "command": "uvx",
      "args": ["$REPO_URL"],
      "timeout": 30000
    }
  }
}
JSON
  ok "escrito $target"
}

print_snippet() {
  cat <<JSON
{
  "mcpServers": {
    "$MCP_NAME": {
      "command": "uvx",
      "args": ["$REPO_URL"],
      "timeout": 30000
    }
  }
}
JSON
}

verify_server() {
  info "Verificando el servidor (handshake MCP real)"
  command -v uv >/dev/null 2>&1 || die "uv no disponible"
  uv run --quiet --with mcp python - "$REPO_URL" <<'PY' || die "el handshake MCP falló"
import asyncio, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

params = StdioServerParameters(command="uvx", args=[sys.argv[1]])

async def main():
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"  ok servidor: {init.server_info.name}")
            if not getattr(init.capabilities.tools, "list_changed", False):
                raise SystemExit("el servidor no soporta tools/list_changed")
            print("  ok soporta tools/list_changed")
            tools = await session.list_tools()
            for tool in tools.tools:
                print(f"  ok tool: {tool.name}")

asyncio.run(main())
PY
}

main() {
  info "Paso 1/3: dependencias"
  install_uv

  info "Paso 2/3: configuración MCP"
  write_mcp_config

  info "Paso 3/3: verificación"
  if [ "${1:-}" = "--check" ]; then
    verify_server
  else
    ok "omitida (usa --check para probarla; descarga ~90 MB la primera vez)"
  fi

  cat <<'DONE'

Listo. Falta el único paso que no se puede automatizar: la conexión se
autoriza en TU navegador, porque Colab abre un WebSocket a ws://localhost.
Ese "localhost" eres tú, no el servidor donde corre el agente.

Siguiente:
  1. Abre tu cliente MCP local en este directorio (Claude Code lee .mcp.json;
     en Gemini CLI/Windsurf pega el JSON de arriba en su configuración).
  2. Pídele: "abre la conexión con Colab".
  3. Se abrirá colab.research.google.com y la sesión se empareja sola
     (el token va en la URL). A partir de ahí aparecen los tools de notebook.
DONE
}

main "$@"
