#!/bin/sh
set -eu

usage() {
    echo "Usage: $0 base | initialized /path/to/validated-reference.sqlite3" >&2
    exit 2
}

[ "$#" -ge 1 ] || usage
target=$1
shift

case "$target" in
    base)
        [ "$#" -eq 0 ] || usage
        docker build --target base -t asm-mcp:base .
        ;;
    initialized)
        [ "$#" -eq 1 ] && [ -f "$1" ] || usage
        snapshot=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
        digest=$(sha256sum "$snapshot" | cut -d ' ' -f 1)
        docker build --target initialized \
            --build-arg "REFERENCE_DB_SHA256=$digest" \
            --secret "id=reference_db,src=$snapshot" \
            -t asm-mcp:initialized .
        ;;
    *)
        usage
        ;;
esac
