#!/bin/sh
# Run this project's own Ruff, even when git is used outside the virtual environment.
for ruff in .venv/Scripts/ruff.exe .venv/bin/ruff; do
  [ -x "$ruff" ] && exec "$ruff" "$@"
done
exec ruff "$@"
