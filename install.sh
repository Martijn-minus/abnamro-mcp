#!/bin/sh
set -eu

mode=${1:-}
case "$mode" in
  --from-pypi|--codex-plugin|--mcp) ;;
  *) printf 'Usage: %s --from-pypi | --codex-plugin | --mcp\n' "$0" >&2; exit 2 ;;
esac

if ! command -v codex >/dev/null 2>&1; then
  printf 'Install the Codex CLI and make sure codex is on your PATH.\n' >&2
  exit 1
fi

umask 077
app_directory="${XDG_DATA_HOME:-$HOME/.local/share}/abnamro-mcp"
marketplace="$app_directory/codex-marketplace"

if [ "$mode" = --from-pypi ]; then
  case "$(uname -s)" in
    Darwin|Linux) ;;
    *) printf 'The Codex plugin installer supports macOS and Linux.\n' >&2; exit 1 ;;
  esac
  mkdir -p "$app_directory"
  uv_command=uv
  if ! command -v uv >/dev/null 2>&1; then
    uv_command="$app_directory/uv-bin/uv"
    if [ ! -x "$uv_command" ]; then
      (
        installer=$(mktemp)
        trap 'rm -f "$installer"' 0
        curl --proto '=https' --tlsv1.2 -fsSL https://astral.sh/uv/install.sh -o "$installer"
        UV_UNMANAGED_INSTALL="$app_directory/uv-bin" sh "$installer"
      )
    fi
  fi

  environment="$app_directory/pypi-venv"
  python="$environment/bin/python"
  if [ ! -x "$python" ]; then
    "$uv_command" --no-config venv --python '>=3.11' "$environment"
  fi
  "$uv_command" --no-config pip install --upgrade --python "$python" \
    --default-index https://pypi.org/simple 'abnamro-mcp[browser]'
else
  project=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
  if ! command -v uv >/dev/null 2>&1; then
    printf 'Install uv or use the --from-pypi installer.\n' >&2
    exit 1
  fi
  uv sync --project "$project" --locked --extra browser

  if [ "$mode" = --mcp ]; then
    exec codex mcp add abnamro -- "$project/.venv/bin/abnamro-mcp" serve
  fi
  python="$project/.venv/bin/python"
fi

"$python" - "$marketplace" <<'PY'
from importlib.metadata import version
import json
import os
import sys
import tempfile
from pathlib import Path

marketplace = Path(sys.argv[1])
plugin = marketplace / "plugins/abnamro"
server = Path(sys.executable).with_name("abnamro-mcp")


def write_config(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        scratch = Path(stream.name)
        try:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
        except BaseException:
            scratch.unlink(missing_ok=True)
            raise
    try:
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


write_config(plugin / ".codex-plugin/plugin.json", {
    "name": "abnamro",
    "version": version("abnamro-mcp"),
    "description": "Import and review your local ABN AMRO bank statements.",
    "mcpServers": "./.mcp.json",
    "requires_local_executor": True,
    "interface": {
        "displayName": "ABN AMRO",
        "shortDescription": "Download CAMT.053 statements and review bank transactions.",
        "category": "Productivity",
        "defaultPrompt": ["Open de ABN AMRO-kaart.", "Welke ABN AMRO-afschriften zijn lokaal beschikbaar?"],
    },
})
write_config(plugin / ".mcp.json", {
    "mcpServers": {"abnamro_plugin": {
        "command": str(server),
        "args": ["serve"],
        "env": {"ABNAMRO_CODEX_PLUGIN": "1"},
    }},
})
write_config(marketplace / ".agents/plugins/marketplace.json", {
    "name": "abnamro-local",
    "interface": {"displayName": "ABN AMRO Local"},
    "plugins": [{
        "name": "abnamro",
        "source": {"source": "local", "path": "./plugins/abnamro"},
        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
        "category": "Productivity",
    }],
})
PY
codex plugin marketplace add "$marketplace"
codex plugin add abnamro@abnamro-local
printf '\nOpen a new Codex chat and ask to open the ABN AMRO card.\n'
