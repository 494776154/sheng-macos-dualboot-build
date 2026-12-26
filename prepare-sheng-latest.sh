#!/usr/bin/env bash
set -euo pipefail

bundle=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "${1:?Usage: bash prepare-sources.sh BUILD_WORKSPACE}"
workspace=$(cd "$1" && pwd)
core="$workspace/UniXNU"
device="$workspace/UniXNU-sheng"
uefi="$workspace/uefi-sheng"

checkout() {
    local path=$1 name=$2 revision=$3 owner=${4:-UniXNU}
    if [[ ! -e "$path/.git" ]]; then
        if [[ -e "$path" ]]; then
            printf 'Expected a dedicated Git checkout at %s\n' "$path" >&2
            exit 1
        fi
        git init -q "$path"
        git -C "$path" remote add origin "https://github.com/$owner/$name.git"
        git -C "$path" fetch --depth 1 origin "$revision"
        git -C "$path" switch --detach FETCH_HEAD
    fi
    if [[ $(git -C "$path" rev-parse HEAD) != "$revision" ]]; then
        printf 'Expected %s at %s\n' "$revision" "$path" >&2
        exit 1
    fi
}

if [[ ${2:-} == --native ]]; then
    checkout "$core" UniXNU 103408657e25764e9189eea9de87a68b95ccbde5 myendless1
    checkout "$device" UniXNU-sheng e61021c7bef8c04c7a8848a1deb538f44be401b4 myendless1
    # Use the live 16 GiB RAM map. The 8 GiB fallback faults in DarwinFlush on this tablet.
    checkout "$uefi" uefi-sheng f8cd5789f33614fabee0901fbb512b050efbaa58
else
    checkout "$core" UniXNU 46e733132a52b16fb92f12802cfbe244814e6f2b
    checkout "$device" UniXNU-sheng d2e65cc112bf0b4d3e9637c8610b33b0e306f77d
    checkout "$uefi" uefi-sheng e0dcc1144a02979a356271fa620bddb945475460
fi
git -C "$core" submodule update --init --recursive --depth 1
if [[ ${2:-} == --native || ! -e "$device/drivers/ShengUfs/.git" ]]; then
    git -C "$device" submodule update --init --recursive --depth 1
fi
# Stage the gitlinks so the fetch and release resolver passes keep these pins.
pin_component() {
    local root=$1 name=$2 revision=$3
    local path="$root/$name"
    if [[ $(git -C "$path" rev-parse HEAD) != "$revision" ]]; then
        git -C "$path" fetch --depth 1 origin "$revision"
        git -C "$path" switch --detach FETCH_HEAD
    fi
    git -C "$root" add -- "$name"
    git -C "$root" submodule update --init --recursive -- "$name"
    [[ $(git -C "$path" rev-parse HEAD) == "$revision" ]]
    printf 'Using %s %s after submodule resolution\n' "$name" "$revision"
}
ufs="$device/drivers/ShengUfs"
if [[ ${2:-} == --native ]]; then
    git -C "$core/kits/XnuPrelink" remote set-url origin https://github.com/myendless1/XnuPrelink.git
    git -C "$device/drivers/QcaBluetooth" remote set-url origin https://github.com/myendless1/QcaBluetooth.git
    git -C "$core/drivers/GopFramebuffer" remote set-url origin https://github.com/myendless1/GopFramebuffer.git
    pin_component "$core" drivers/GopFramebuffer d8bfc12b6f2a195e831c8276683b4481073f1ff8
    pin_component "$core" drivers/Adreno740 f24b2ab38acba6ba0bfbde88f94f1d4bed8ffd31
    pin_component "$core" kits/XnuPrelink a16e1e59edf494ceb82bf96279b5aa942d7d89e2
    pin_component "$device" drivers/QcaBluetooth c5d4b3061b930b7a04be6116d2bb34b3e5844249
    [[ $(git -C "$core/drivers/NativeMetal" rev-parse HEAD) == 7b8620cbd28a257d87d67d1ce3298dd4ad7f8911 ]]
    [[ $(git -C "$core/drivers/DarwinBoot" rev-parse HEAD) == 28bf7aead2e1aa5db8433c58db5d3c9bad8bc71d ]]
    [[ $(git -C "$ufs" rev-parse HEAD) == d9cdb02ce0f9a601224612cbbc791dc71c101801 ]]
else
    pin_component "$device" drivers/Ath12kWifi 9b1a49c5b6590898cdbc332803669d9592a8a15f
    pin_component "$device" drivers/QcaBluetooth 745fa8722f8c65e7f63bdd84e4158e7d58d7bfcd
    pin_component "$device" drivers/ShengUfs d5fd32be6ec019e2dc08d7057e8d857f8d64c87f
    pin_component "$core" drivers/GopFramebuffer 85d08736a8c1015dfd031723e4c70ed682d20f7d
    pin_component "$core" drivers/ArmCpu d60634489d2e9d03c9dd9b6ed3f86b78716769ca
    pin_component "$core" drivers/RamBlock 847e7207056bd9d2b93543b43cc272fdf6ebf57d
    pin_component "$core" drivers/Adreno740 5c79c4f4097b2acf7f0cf0d93f774d39a4fa677e
    pin_component "$core" kits/ArmSmmu4K 07cc0d00fde56a0c7623f32204ad83d7123d2ad8

    [[ $(git -C "$core/drivers/AdrenoMetal" rev-parse HEAD) == bfb49d4e7230e03898a51dea0d51c2ba79e69645 ]]
    [[ $(git -C "$core/drivers/DarwinBoot" rev-parse HEAD) == 59fcf5d493a579d1a8a81b758a06686ff23f3910 ]]
fi

# The shared partition patch also contains a README hunk for older ShengUfs.
git -C "$ufs" apply --check --exclude=README.md "$bundle/patches/sheng-ufs.patch"
git -C "$ufs" apply --exclude=README.md "$bundle/patches/sheng-ufs.patch"
python3 "$bundle/adapt-sheng-latest.py" "$core" "$device" "$uefi" "${2:-}"
python3 "$device/scripts/check-ath12k-exports.py"
PYTHONPATH="$core/scripts" python3 - "$device/board.toml" <<'PY'
from pathlib import Path
import sys
import tomllib

from unixnu.profiles import merge

board = tomllib.loads(Path(sys.argv[1]).read_text())
profile = board['os_overrides']['macos-27.3-26C62' if 'macos-27.3-26C62' in board['os_overrides'] else 'macos-27.3-26C5035r']
payload = merge(board, profile)['payload']
if payload.get('panic_screen') is not False or payload.get('entry_probe_reset_delay'):
    raise SystemExit('Unexpected entry probe in the resolved macOS payload')
window_args = [arg for arg in payload['kernel_args'] if arg.startswith('window-auto=')]
if window_args != ['window-auto=0'] or int(payload['adt']['owned_memory_size'], 0) != 10 << 30:
    raise SystemExit('DarwinBoot must use the configured 10 GiB window')
print('PASS: macOS payload skips the optional panic renderer and entry reset probe')
print('PASS: DarwinBoot uses the configured 10 GiB window')
PY
