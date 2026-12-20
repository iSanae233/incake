#!/bin/bash
# Package the existing signed bundle without rebuilding or renaming it.
set -euo pipefail
app=${1:?Expected app bundle}
output=${2:?Expected destination DMG}
work=${3:?Expected private build directory}
name=$(basename "$app" .app)
[[ -d "$app" && ! -e "$output" && ! -L "$output" ]] || {
    echo "Missing app or destination already exists: $output" >&2
    exit 1
}
mountpoint="$work/mounted"
mkdir "$work/image" "$mountpoint"
ditto "$app" "$work/image/$name.app"
ln -s /Applications "$work/image/Applications"
image="$work/image.dmg"
# macOS 15 has diskutil image, but cannot create a named volume from a folder.
help=$(diskutil image create from --help 2>&1 || true)
if [[ $help == *--volumeName* ]]; then
    diskutil image create from --format UDZO --volumeName "$name" "$work/image" "$image"
else
    hdiutil create -srcfolder "$work/image" -volname "$name" -format UDZO "$image"
fi
hdiutil verify "$image"
diskutil image attach --readOnly --nobrowse --mountPoint "$mountpoint" "$image"
trap 'diskutil eject "$mountpoint"' EXIT
codesign --verify --strict --deep "$mountpoint/$name.app"
python3.12 -ISB "$(dirname "$0")/../tools/check_macos_upgrade.py" --compare-bundles "$app" "$mountpoint/$name.app"
test "$(readlink "$mountpoint/Applications")" = /Applications
diskutil eject "$mountpoint"
trap - EXIT
mv "$image" "$output"
