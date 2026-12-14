#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
case "${1:-}" in
  --codex-plugin|--mcp) ;;
  *) printf 'Usage: %s --codex-plugin | --mcp\n' "$0" >&2; exit 2 ;;
esac
command -v uv >/dev/null
command -v codex >/dev/null
uv sync --project "$project" --locked --extra browser

if [ "$1" = --mcp ]; then
  exec codex mcp add abnamro -- "$project/.venv/bin/abnamro-mcp" serve
fi

umask 077
marketplace="${XDG_DATA_HOME:-$HOME/.local/share}/abnamro-mcp/codex-marketplace"
uv run --project "$project" --locked --extra browser python - "$project" "$marketplace" <<'PY'
import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

project, marketplace = map(Path, sys.argv[1:])
version = tomllib.loads((project / "pyproject.toml").read_text())["project"]["version"]
plugin = marketplace / "plugins/abnamro"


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
    "version": version,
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
        "command": str(project / ".venv/bin/abnamro-mcp"),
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
exec codex plugin add abnamro@abnamro-local
