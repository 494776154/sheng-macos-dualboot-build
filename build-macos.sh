#!/usr/bin/env bash
set -euo pipefail

if [[ $(uname -s) != Darwin ]]; then
    printf 'The macOS build requires Xcode, hdiutil, diskutil and aea on macOS.\n' >&2
    exit 1
fi
bundle=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
workspace=${1:?Usage: bash build-macos.sh BUILD_WORKSPACE [--kernel-only]}
kernel_only=false
if [[ ${2:-} == --kernel-only ]]; then
    kernel_only=true
fi
export DEVELOPER_DIR=${DEVELOPER_DIR:-/Applications/Xcode_26.6.app/Contents/Developer}
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'
xcodebuild -version
tools=(dtc fdtget fdtput mformat mcopy compression_tool)
if ! $kernel_only; then
    tools+=(aea hdiutil diskutil ipsw)
fi
for tool in "${tools[@]}"; do
    command -v "$tool" >/dev/null || { printf 'Missing build tool: %s\n' "$tool" >&2; exit 1; }
done

if ! $kernel_only && [[ -z ${UNIXNU_UNIQUE_CHIP_ID:-} ]]; then
    read -rsp 'Platform seed (16 hex digits from fastboot getvar cpuid): ' UNIXNU_UNIQUE_CHIP_ID
    printf '\n'
fi
if ! $kernel_only && [[ ! $UNIXNU_UNIQUE_CHIP_ID =~ ^[a-fA-F0-9]{16}$ || $UNIXNU_UNIQUE_CHIP_ID == 0000000000000000 ]]; then
    printf 'Platform seed must contain the complete nonzero 16-digit CPUID.\n' >&2
    exit 1
fi
export UNIXNU_UNIQUE_CHIP_ID
export UNIXNU_SHENG_ROOT_PARTITION=linux

bash "$bundle/prepare-sheng-latest.sh" "$workspace"
python3 - "$workspace/UniXNU" "$workspace/UniXNU-sheng" <<'PY'
import base64
import hashlib
import json
import os
from pathlib import Path
import sys

core, device = map(Path, sys.argv[1:])
patch = core / 'patches/xnu-12377/native-4k-bootstrap-capacity.patch'
source = patch.read_text()
old = '''+/* Native 4 KiB: two roots plus up to seven L2 pages per 6 GiB mapping.
+ * The physical and virtual bases may each straddle an extra 1 GiB region.
+ */
+#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * 16)'''
new = '''+/* Native 4 KiB: two roots plus up to fourteen L2 pages per 13 GiB mapping.
+ * Match the sheng 16 GB test patch; keep the existing bounds check.
+ */
+#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * 48)'''
if source.count(old) != 1:
    raise SystemExit('Expected the pinned native 4 KiB bootstrap pool')
patch.write_text(source.replace(old, new))

bundle = base64.b64decode(os.environ['UNIXNU_BOOT48_ROOT_POLICIES_B64'], validate=True)
if len(bundle) != 395 + 3 * 544 or bundle[:8] != b'VROOTKEY':
    raise SystemExit('Expected the authenticated installed root policies')
key = bundle[:395]
digest = hashlib.sha256(key).digest()
root = device / 'scripts/policies/macos-27.3-26C5035r'
for offset, name in enumerate(('OS', 'SystemOS', 'App')):
    policy = root / name
    header = bundle[395 + offset * 544:395 + (offset + 1) * 544]
    record = json.loads((policy / 'verification.json').read_text())
    if header[56:88].hex() != record['image_sha256'] or header[120:152] != digest:
        raise SystemExit(name + ': root policy does not match the pinned image and key')
    record['trusted_key_sha256'] = digest.hex()
    (policy / 'verification.json').write_text(json.dumps(record, indent=2) + '\n')
    (policy / 'trusted-key.bin').write_bytes(key)
    (policy / 'manifest.header.bin').write_bytes(header)
PY
cd "$workspace/UniXNU"
target=out/sheng/macos-27.3-26C5035r/sheng_macos
if ! $kernel_only; then
    mkdir -p "$target/runtime"
    install -m 600 "${UNIXNU_BOOT48_DATA_SEED:?Verified 730 GiB Data seed required}" "$target/runtime/data.dbr"
fi

if [[ -z ${CLANG_BIN:-} ]]; then
    llvm=$(brew --prefix llvm@22)
    lld=$(brew --prefix lld@22)
    mkdir -p .cache/edk2-llvm22
    for tool in clang llvm-lib llvm-rc; do
        ln -sfn "$llvm/bin/$tool" ".cache/edk2-llvm22/$tool"
    done
    ln -sfn "$lld/bin/lld-link" .cache/edk2-llvm22/lld-link
    export CLANG_BIN="$PWD/.cache/edk2-llvm22/"
fi

./unixnu defconfig sheng_macos_defconfig -D ../UniXNU-sheng --os macos-27
./unixnu fetch --os macos-27
python3 "$bundle/pin-wifi-freebsd.py" ../UniXNU-sheng/drivers/Ath12kWifi
if $kernel_only; then
    # Reuse the installed ADT, Data seed, and GPU addon during local packaging.
    python3 ../UniXNU-sheng/scripts/extract-files.py --device ../UniXNU-sheng
    python3 ../UniXNU-sheng/drivers/Ath12kWifi/tools/fetch-sources.py
    python3 - "$target/.config" <<'PY'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
config, count = re.subn(r'^CONFIG_XNU_OWNER_DATA_VOLUME_UUID=.*$',
                       'CONFIG_XNU_OWNER_DATA_VOLUME_UUID="2F830E08-150C-4F4E-B92B-B456FB71E467"',
                       path.read_text(), flags=re.M)
if count != 1:
    raise SystemExit('Expected a single Data volume setting')
path.write_text(config)
PY
    ./unixnu build kernel -D ../UniXNU-sheng --os macos-27
    python3 - "$target" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

target = Path(sys.argv[1])
kernel = (target / 'kernel/kernel.macho').read_bytes()
record = json.loads((target / 'kernel/kernel.json').read_text())
sha = hashlib.sha256(kernel).hexdigest()
if record['candidate_sha256'] != sha or kernel.count(b'2F830E08-150C-4F4E-B92B-B456FB71E467') != 1:
    raise SystemExit('Prelinked kernel digest or Data UUID mismatch')
if record['adreno_abi_sha256'] != '055e552912dc5ca9da76e8ad3fbe6eabbe0adf05364bb9611dc4c7790ab2a4b0':
    raise SystemExit('Kernel ABI differs from the installed Adreno GPU addon')
storage = target / 'tree/build/sheng-source-storage'
if '-DUNIXNU_SHENG_ROOT_PARTITION="linux"' not in json.loads((storage / 'NativeUfs.command.json').read_text()):
    raise SystemExit('Unexpected storage target')
print(f'== kernel.macho: {len(kernel)} bytes sha256 {sha}')
PY
    exit 0
fi
python3 ../UniXNU-sheng/scripts/prepare-macos-install.py --reuse-policies
../UniXNU-sheng/scripts/package.sh --os macos-27 --uefi ../uefi-sheng
python3 - "$target" <<'PY'
import json
import sys
from pathlib import Path

target = Path(sys.argv[1])
runtime = json.loads((target / 'runtime/inputs.json').read_text())
if runtime['data_volume_uuid'] != '2F830E08-150C-4F4E-B92B-B456FB71E467':
    raise SystemExit('The compiler did not bind the installed Data UUID')
if runtime['inputs']['data_ramdisk']['sha256'] != '796aa039919834032aeb20724447346d193dd1f9548333c0c9dc7925d9508417':
    raise SystemExit('The runtime did not preserve the supplied Data seed')
config = (target / '.config').read_text()
if 'CONFIG_XNU_OWNER_DATA_VOLUME_UUID="2F830E08-150C-4F4E-B92B-B456FB71E467"' not in config:
    raise SystemExit('The selected XNU configuration uses a different Data UUID')
record = target / 'tree/build/sheng-source-storage/NativeUfs.command.json'
command = json.loads(record.read_text())
if '-DUNIXNU_SHENG_ROOT_PARTITION="linux"' not in command:
    raise SystemExit('Refusing to package a boot image without the linux GPT target')
if not 0 < (target / 'boot/boot.img').stat().st_size <= 201326592:
    raise SystemExit('The boot image exceeds the 192 MiB boot_b partition')
PY
