"""Keep the validated Mac and HyperOS layout on the pinned upstream revisions."""
from pathlib import Path
import sys
import tomllib

core, device, uefi = map(Path, sys.argv[1:])


def replace(source, old, new, path):
    if source.count(old) != 1:
        raise SystemExit(f'{path}: expected one source anchor: {old.splitlines()[0]}')
    return source.replace(old, new)


path = core / 'scripts/build-sheng-source-storage.py'
source = path.read_text()
anchor = "    objects, inputs = [], {}\n"
updated = replace(source, anchor, """    root_partition = os.environ.get('UNIXNU_SHENG_ROOT_PARTITION', 'userdata')
    if root_partition not in ('userdata', 'linux'):
        parser.error('invalid ShengUfs root partition')
""" + anchor, path)
anchor = "        command = build.compile_command(record, source, output, includes, flags)\n"
updated = replace(updated, anchor, anchor + '''        if root_partition == 'linux' and source.name in ('NativeUfs.cpp', 'SourceStorage.cpp'):
            command.append('-DUNIXNU_SHENG_ROOT_PARTITION="linux"')
''', path)
path.write_text(updated)

path = device / 'package/SourceStorage.cpp'
source = path.read_text()
anchor = '  if (!native_ufs_part_find("userdata", &lun, &part, &partBlocks)) { printf("ufsbench: no userdata\\n"); return; }'
updated = replace(source, anchor, '''#ifndef UNIXNU_SHENG_ROOT_PARTITION
#define UNIXNU_SHENG_ROOT_PARTITION "userdata"
#endif
  if (!native_ufs_part_find(UNIXNU_SHENG_ROOT_PARTITION, &lun, &part, &partBlocks)) {
    printf("ufsbench: expected root partition is absent\\n");
    return;
  }''', path)
path.write_text(updated)

path = device / 'board.toml'
source = path.read_text()
profile = 'macos-27.3-26C5035r'
payload = f'["os_overrides"."{profile}"."payload"]'
start = source.index(payload)
prefix, body = source[:start], source[start:]
# The current macOS kernel's padding is 15 bytes too small for the optional renderer.
body = replace(body, '"timeout" = 1\n', '"timeout" = 90\n"panic_screen" = false\n', path)
body = replace(body, '"owned_memory_size" = "0x180000000"', '"owned_memory_size" = "0x280000000"', path)
# DarwinBoot otherwise replaces the configured window with the full high bank.
body = replace(body, '"kernel_args" = ["debug=0x14e",',
               '"kernel_args" = ["window-auto=0", "debug=0x14e",', path)
body = replace(body, '"data_gib" = 210', '"data_gib" = 730', path)
body = replace(body, '"max_image_bytes" = 202375168', '"max_image_bytes" = 201326592', path)
updated = prefix + body
board = tomllib.loads(updated)
build = board['os_overrides'][profile]['payload']
assert build['adt']['owned_memory_size'] == '0x280000000'
assert build['runtime']['data_gib'] == 730
assert 'data-reset=1' in build['install']['confirm_args']
assert 'data-reset=1' not in build['kernel_args'] and 'aks-sls=3' not in build['kernel_args']
path.write_text(updated)

path = uefi / 'Platforms/Xiaomi/shengPkg/Library/MemoryMapLib/MemoryMapLib.c'
source = path.read_text()
anchor = '  {"IPC_ROUTER_TOP", 0x00400000, 0x00100000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},'
updated = replace(source, anchor, '''  {"GCC", 0x00100000, 0x00200000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},
  {"UFS", 0x01D80000, 0x00010000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},
''' + anchor, path)
path.write_text(updated)


path = core / 'scripts/build-adreno-metal-bridge.py'
source = path.read_text()
anchor = "if ARM64E:\n    env['RUSTC_BOOTSTRAP'] = '1'\n"
updated = replace(source, anchor, anchor + '''if args.target == 'macos27':
    # Outlined Rust helpers can inherit an indirect branch target from their
    # caller. Generate ordinary functions so the existing PAC audit can
    # verify the instructions without changing its acceptance rules.
    codegen = ['-C', 'llvm-args=-enable-machine-outliner=never']
    encoded = env.get('CARGO_ENCODED_RUSTFLAGS')
    flags = encoded.split(chr(31)) if encoded else env.get('RUSTFLAGS', '').split()
    env['CARGO_ENCODED_RUSTFLAGS'] = chr(31).join(flags + codegen)
    identity['rust_codegen'] = codegen
''', path)
path.write_text(updated)


# The merged board uses the country getter from the companion driver work.
# Publish the same country the pinned driver already passes to the AWDL bridge.
wifi = device / 'drivers/Ath12kWifi'
path = wifi / 'include/nw_abi.h'
source = path.read_text()
anchor = 'void nw_wifi_status_get(struct nw_wifi_status *st);\n'
updated = replace(source, anchor, anchor + 'void nw_wifi_country_get(char cc[3]); /* cached alpha2, or "XX" when unavailable */\n', path)
path.write_text(updated)

path = wifi / 'src/nw_wifi.c'
source = path.read_text()
anchor = 'static void sync_awdl_country(void) {\n'
updated = replace(source, anchor, '''static uint32_t nw_country_cache;

void nw_wifi_country_get(char cc[3]) {
  if (!cc) return;
  const uint32_t cached = __atomic_load_n(&nw_country_cache, __ATOMIC_RELAXED);
  cc[0] = cached ? (char)(cached >> 8) : 'X';
  cc[1] = cached ? (char)(cached & 0xffu) : 'X';
  cc[2] = 0;
}

''' + anchor, path)
anchor = '  if (src) nw_awdl_bridge_notify_country(src);\n'
updated = replace(updated, anchor, '''  const uint32_t cached = src ? ((uint32_t)(uint8_t)src[0] << 8) | (uint8_t)src[1] : 0;
  __atomic_store_n(&nw_country_cache, cached, __ATOMIC_RELAXED);
''' + anchor, path)
anchor = '  g_hw = NULL; nw_wifi_buffer_pool_configure(0);\n'
updated = replace(updated, anchor, '  __atomic_store_n(&nw_country_cache, 0, __ATOMIC_RELAXED);\n' + anchor, path)
path.write_text(updated)

path = device / 'scripts/build-ath12k-wifi.py'
source = path.read_text()
anchor = "keep.add('_nw_wifi_set_platform')\n"
path.write_text(replace(source, anchor, anchor + "keep.add('_nw_wifi_country_get')\n", path))

# The pinned Bluetooth driver has no optional AWDL channel-6 callback.
# A weak import still leaves an unresolved reference in the ARM64e kernel link.
path = device / 'package/WifiAwdl.cpp'
source = path.read_text()
source = replace(source,
                 'extern "C" void sheng_bt_set_awdl_coex(int active) __attribute__((weak_import));\n',
                 '', path)
source = replace(source, '''void onAwdlBtCoexChanged(int ch6_active) {
  if (sheng_bt_set_awdl_coex) sheng_bt_set_awdl_coex(ch6_active);
}

''', '', path)
source = replace(source, '  onAwdlBtCoexChanged,\n', '  nullptr,\n', path)
source = replace(source, '''// nw_wifi_awdl_* ABI, propagates ch 6 BT coexistence to QcaBluetooth, and
''', '''// nw_wifi_awdl_* ABI and
''', path)
path.write_text(source)


def wifi_calls(path):
    import re
    text = re.sub(r'/\*.*?\*/|//[^\n]*', '', path.read_text(), flags=re.S)
    return set(re.findall(r'\b(nw_wifi_[A-Za-z0-9_]+)\s*\(', text))


declared = set().union(*(wifi_calls(path) for path in (wifi / 'include').glob('*.h')))
board_calls = set().union(*(wifi_calls(path) for path in (device / 'package').glob('*.cpp')))
if missing := board_calls - declared:
    raise SystemExit('Sheng calls absent from Ath12kWifi headers: ' + ', '.join(sorted(missing)))
print(f'PASS: all {len(board_calls)} board Wi-Fi calls are in the selected driver headers')
