#!/usr/bin/env bash
set -euo pipefail

bundle=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "${1:?Usage: bash prepare-sources.sh BUILD_WORKSPACE}"
workspace=$(cd "$1" && pwd)
core="$workspace/UniXNU"
device="$workspace/UniXNU-sheng"
uefi="$workspace/uefi-sheng"

checkout() {
    local path=$1 name=$2 revision=$3
    if [[ ! -e "$path/.git" ]]; then
        if [[ -e "$path" ]]; then
            printf 'Expected a dedicated Git checkout at %s\n' "$path" >&2
            exit 1
        fi
        git init -q "$path"
        git -C "$path" remote add origin "https://github.com/UniXNU/$name.git"
        git -C "$path" fetch --depth 1 origin "$revision"
        git -C "$path" switch --detach FETCH_HEAD
    fi
    if [[ $(git -C "$path" rev-parse HEAD) != "$revision" ]]; then
        printf 'Expected %s at %s\n' "$revision" "$path" >&2
        exit 1
    fi
}

checkout "$core" UniXNU 46e733132a52b16fb92f12802cfbe244814e6f2b
checkout "$device" UniXNU-sheng 639d6a008625ea9c47c5f1f59cc43bbc1641c5fb
checkout "$uefi" uefi-sheng e0dcc1144a02979a356271fa620bddb945475460
git -C "$core" submodule update --init --recursive --depth 1
if [[ ! -e "$device/drivers/ShengUfs/.git" ]]; then
    git -C "$device" submodule update --init --recursive --depth 1
fi
# Stage the gitlinks so the fetch and release resolver passes keep these pins.
pin_driver() {
    local root=$1 name=$2 revision=$3
    local path="$root/drivers/$name"
    if [[ $(git -C "$path" rev-parse HEAD) != "$revision" ]]; then
        git -C "$path" fetch --depth 1 origin "$revision"
        git -C "$path" switch --detach FETCH_HEAD
    fi
    git -C "$root" add -- "drivers/$name"
    git -C "$root" submodule update --init --recursive -- "drivers/$name"
    [[ $(git -C "$path" rev-parse HEAD) == "$revision" ]]
    printf 'Using %s %s after submodule resolution\n' "$name" "$revision"
}
pin_driver "$device" Ath12kWifi 1846d2db2bc0adba9ce5a3de7283a958544ef94c
pin_driver "$device" QcaBluetooth 745fa8722f8c65e7f63bdd84e4158e7d58d7bfcd
pin_driver "$core" GopFramebuffer f39d82b40cab5a77c9f54c78585e58a6b46dc28e

ufs="$device/drivers/ShengUfs"
[[ $(git -C "$ufs" rev-parse HEAD) == 8f7ea0f20edef952a62233275c2e1ac659f281e2 ]]
[[ $(git -C "$core/drivers/AdrenoMetal" rev-parse HEAD) == bfb49d4e7230e03898a51dea0d51c2ba79e69645 ]]
[[ $(git -C "$core/drivers/DarwinBoot" rev-parse HEAD) == 59fcf5d493a579d1a8a81b758a06686ff23f3910 ]]

git -C "$ufs" apply --check "$bundle/patches/sheng-ufs.patch"
git -C "$ufs" apply "$bundle/patches/sheng-ufs.patch"
python3 "$bundle/adapt-sheng-latest.py" "$core" "$device" "$uefi"
python3 "$device/scripts/check-ath12k-exports.py"
PYTHONPATH="$core/scripts" python3 - "$device/board.toml" <<'PY'
from pathlib import Path
import sys
import tomllib

from unixnu.profiles import merge

board = tomllib.loads(Path(sys.argv[1]).read_text())
profile = board['os_overrides']['macos-27.3-26C5035r']
payload = merge(board, profile)['payload']
if payload.get('panic_screen') is not False or payload.get('entry_probe_reset_delay'):
    raise SystemExit('Unexpected entry probe in the resolved macOS payload')
window_args = [arg for arg in payload['kernel_args'] if arg.startswith('window-auto=')]
if window_args != ['window-auto=0'] or int(payload['adt']['owned_memory_size'], 0) != 10 << 30:
    raise SystemExit('DarwinBoot must use the configured 10 GiB window')
print('PASS: macOS payload skips the optional panic renderer and entry reset probe')
print('PASS: DarwinBoot uses the configured 10 GiB window')
PY
