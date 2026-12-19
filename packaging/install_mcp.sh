#!/bin/sh
set -eu
umask 077
if [ "$#" -ne 1 ]; then
    echo 'Usage: /bin/sh install.sh "/Applications/incake.app"' >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd -P)
app=$(cd "$1" && pwd -P)
/usr/bin/codesign --verify --deep --strict "$app"
exec "$app/Contents/Resources/runtime/bin/python3.12" -I -B -X utf8 "$here/install.py" --app "$app"
