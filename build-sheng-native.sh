#!/usr/bin/env bash
# Staging only. Never boot the intermediate image: the real Data and
# device identity are restored during the verified local repack.
set -euo pipefail
bundle=$(cd "$(dirname "$0")" && pwd)
workspace=${1:?Specify an absolute staging directory}
[[ $workspace = /* && $(uname -s) == Darwin && $(uname -m) == arm64 ]]
umask 077
core="$workspace/UniXNU"
device="$workspace/UniXNU-sheng"
pages=${2:-16k}
case "$pages" in
    16k) UNIXNU_PAGE_SIZE=16384; config=sheng_macos ;;
    *) echo 'The 26C62 upgrade requires 16k' >&2; exit 2 ;;
esac
target="$core/out/sheng/macos-27.3-26C62/$config"
export UNIXNU_SHENG_ROOT_PARTITION=linux UNIXNU_PAGE_SIZE UNIXNU_GPU_BACKEND=native
export NATIVE_METAL_DIR="$core/drivers/NativeMetal" UNIXNU_NATIVEMETAL_DIR="$core/drivers/NativeMetal"
export UNIXNU_UNIQUE_CHIP_ID=5348454E47563136

bash "$bundle/prepare-sheng-latest.sh" "$workspace" --native

curl --fail --silent --show-error --location --retry 1 \
    https://raw.githubusercontent.com/SharkyWoA/UEFI-sheng/e7e41eade8b81c1d2c8e67955d0651e403ba3429/Include/BootResetCore.h \
    -o "$workspace/BootResetCore.h"
python3 "$bundle/boot-picker/prepare-native-menu.py" "$core" "$workspace/BootResetCore.h"

# Use upstream's minimal runtime test fixture to bind the installed volume
# UUID without uploading the user's APFS image or initializing any volume.
python3 - "$workspace/staging.dbr" <<'PY'
from pathlib import Path
import struct, sys, uuid
block = bytearray(4096)
block[32:36] = b'APSB'
block[240:256] = uuid.UUID('2F830E08-150C-4F4E-B92B-B456FB71E467').bytes
Path(sys.argv[1]).write_bytes(struct.pack('<8sIIQQQQ', b'DBRDISK1', 1, 4096, 4096, 1, 0, 4096) + block)
PY

export CLANG_BIN="$workspace/edk2-bin/"
mkdir -p "$CLANG_BIN"
llvm=$(brew --prefix llvm@22)
for tool in clang llvm-lib llvm-rc llvm-nm llvm-objcopy; do
    ln -s "$llvm/bin/$tool" "$CLANG_BIN$tool"
done
ln -s "$(brew --prefix lld@22)/bin/lld-link" "${CLANG_BIN}lld-link"
python3 "$bundle/pin-wifi-freebsd.py" "$device/drivers/Ath12kWifi"
cd "$device"
python3 "$bundle/prepare-26c62-root.py" "$core" "$device" "$target"
bash scripts/package.sh --os macos-27.3-26C62 --page-size "$pages" --ram 16gb --gpu-backend native \
    --unixnu "$core" --uefi "$workspace/uefi-sheng" --data-ramdisk "$workspace/staging.dbr"

stage="$workspace/native-stage"
mkdir "$stage"
cp "$target/userdata/unixnu-root.json" "$stage/"
cp "$target/tree/build/sheng-source-storage/root-policies.bin" "$stage/"
test "$(git -C "$core/kits/XnuPrelink" rev-parse HEAD)" = a16e1e59edf494ceb82bf96279b5aa942d7d89e2
test "$(git -C "$device/drivers/QcaBluetooth" rev-parse HEAD)" = c5d4b3061b930b7a04be6116d2bb34b3e5844249
cmp "$target/boot/boot.img" "$target/boot/boot-16gb.img"
cp "$target/boot/boot-16gb.img" "$stage/staging-boot.img"
cp "$workspace/uefi-sheng/Build/shengPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd" "$stage/"
cp "$target/kernel/kernel.json" "$target/payload/payload.json" "$stage/"
python3 - "$stage" "$target" "$(git -C "$bundle" rev-parse HEAD)" <<'PY'
import hashlib, json, os, subprocess, sys
from pathlib import Path
stage, target = map(Path, sys.argv[1:3])
def sha(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()
# Validate the actual staged driver sources after the release resolver has run.
drivers = {}
for name, expected, pattern in [
    ('Adreno740', 'f24b2ab38acba6ba0bfbde88f94f1d4bed8ffd31', 'NativeAdreno*'),
    ('GopFramebuffer', 'd8bfc12b6f2a195e831c8276683b4481073f1ff8', 'Native*'),
]:
    src = stage.parent / 'UniXNU/drivers' / name
    rev = subprocess.check_output(['git', '-C', src, 'rev-parse', 'HEAD'], text=True).strip()
    if rev != expected:
        raise SystemExit('Driver revision changed during build: ' + name)
    subprocess.run(['git', '-C', src, 'diff', '--exit-code', 'HEAD', '--'], check=True)
    files = {p.name:sha(p) for p in src.glob(pattern) if p.suffix in ('.cpp', '.h') and p.is_file()}
    if not files or any(sha(target / 'tree/drivers' / name / f) != h for f,h in files.items()):
        raise SystemExit('Resolved driver mismatch: ' + name)
    drivers[name] = dict(revision=rev, files=files)
    print('PASS: driver', name, rev, len(files), 'sources')
page_size = int(os.environ['UNIXNU_PAGE_SIZE'])
stamp = stage.parent / 'uefi-sheng/Build/shengPkg/DEBUG_CLANGPDB/.unixnu-defines.json'
if json.loads(stamp.read_text()).get('SHENG_RAM_GB') != '16':
    raise SystemExit('Expected the 16 GiB UEFI memory map')
config = dict(line.split('=', 1) for line in (target / '.config').read_text().splitlines()
              if line.startswith('CONFIG_') and '=' in line)
if (config.get('CONFIG_XNU_ARM64_16K_PAGES') != ('y' if page_size == 16384 else 'n')
        or config.get('CONFIG_XNU_NATIVE_CS_HASH_CACHE') != ('n' if page_size == 16384 else 'y')
        or config.get('CONFIG_XNU_OWNER_DATA_VOLUME_UUID') != '"2F830E08-150C-4F4E-B92B-B456FB71E467"'):
    raise SystemExit('Unexpected kernel configuration')
storage = target / 'tree/build/sheng-source-storage/NativeUfs.command.json'
if '-DUNIXNU_SHENG_ROOT_PARTITION="linux"' not in json.loads(storage.read_text()):
    raise SystemExit('Unexpected UFS root partition')
kernel = json.loads((stage / 'kernel.json').read_text())
payload = json.loads((stage / 'payload.json').read_text())
seed = sha(stage.parent / 'staging.dbr')
if (kernel['page_size'] != page_size
        or kernel['adreno_abi_sha256'] != '94c04889d1a1659311a8e0775e7a5ed8b2adfdcf590e7aff54f5da59c5df4584'
        or kernel['adreno_abi_sha256'] != sha(target / 'tree/drivers/Adreno740/NativeAdrenoABI.h')
        or kernel['candidate_sha256'] != payload['payload_kernel_sha256']
        or payload['data_ramdisk_sha256'] != seed or not payload['gpu_addon_sha256']
        or not payload['trust_cache_sha256'] or (stage / 'SILICIUM_UEFI.fd').stat().st_size != 3 << 20):
    raise SystemExit('Kernel, GPU, firmware or staging Data verification failed')
files = {p.name:sha(p) for p in stage.iterdir()}
manifest = dict(commit=sys.argv[3], drivers=drivers, sha256=files, gpu_backend='native', page_size=page_size, seed_sha256=seed)
(stage / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
print('PASS: encrypted staging inputs ready for local repack')
PY
