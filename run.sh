#!/bin/sh
# Single entry point. ./run.sh            full pipeline (submits applications)
#                     ./run.sh --dry-run  fill forms, never click submit
unset VIRTUAL_ENV
cd "$(dirname "$0")" && exec uv run python -m jobpipe "$@"
