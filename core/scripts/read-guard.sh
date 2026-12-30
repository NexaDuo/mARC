#!/bin/sh
# Compatibility entrypoint for catalogs with an existing shell command.
dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P) || exit 2
exec python3 -I "$dir/read_guard.py"
