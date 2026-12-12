#!/bin/sh
set -eu

directory=${ASM_MCP_XML_DIR:-./data/xml}
mkdir -p "$directory"
staging=$(mktemp -d "$directory/.download.XXXXXX")
trap 'rm -rf -- "$staging"' EXIT
trap 'exit 1' HUP INT TERM

curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 \
    --proto '=https' --proto-redir '=https' \
    --output "$staging/data-latest.xml" \
    'https://www.intel.com/content/dam/develop/public/us/en/include/intrinsics-guide/data-latest.xml'
curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 \
    --proto '=https' --proto-redir '=https' \
    --output "$staging/instructions.xml" 'https://uops.info/instructions.xml'

mv -- "$staging/data-latest.xml" "$staging/instructions.xml" "$directory/"
printf 'Saved Intel Intrinsics Guide and uops.info XML in %s\n' "$directory"
