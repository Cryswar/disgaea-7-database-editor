#!/bin/sh
cd "$(dirname "$0")" || exit 1
if [ -f ./tools/uv ]; then
    UV=./tools/uv
    chmod u+x "$UV" ./tools/d7db-tool || exit 1
elif command -v uv >/dev/null 2>&1; then
    UV=uv
elif [ -x "$HOME/.local/bin/uv" ]; then
    UV="$HOME/.local/bin/uv"
else
    echo "Download the ZIP for your system from Releases, or install uv for a source build." >&2
    exit 1
fi
echo "Starting D7 Editor. First launch downloads Python and packages."
exec "$UV" run --frozen --python 3.14 python -m editor "$@"
