"""Keep the validated Mac and HyperOS layout on the pinned upstream revisions."""
from pathlib import Path
import os
import sys
import tomllib

core, device, uefi = map(Path, sys.argv[1:4])
native = sys.argv[4:] == ['--native']
hybrid = native and os.environ.get('UNIXNU_PAGE_SIZE', '16384') == '16384'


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
if hybrid:
    # Match the kernel VA offset inside the 32 MiB bootstrap block on this 16 GiB sheng.
    body = replace(body, '"owned_memory_size" = "0x280000000"',
                   '"owned_memory_size" = "0x280000000"\n"owned_memory_floor" = "0x8c1000000"', path)
if native:
    # Keep the installed login policy and display arguments with the new GPU.
    body = replace(body, '"aks=1", "aks-sls=3",', '"aks=1",', path)
    body = replace(body, '"window-auto=0",', '"window-auto=0", "vt-paravirt=0", "dpu-vblank=1", "gop-hw-vblank=1",', path)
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


if native:
    if (board['arch']['page_size'] != 16384 or build['runtime']['gpu_backend'] != 'native'
            or '0xd0000000:0x11000' not in build['adt']['owned_memory_outside_reserved']):
        raise SystemExit('Expected 16K NativeMetal with panel DMA reservation')
    # If native data moved, the empty prelink marker must still delimit the retained kexts in KC __DATA.
    path = core / 'kits/XnuPrelink/fileset_layout.py'
    anchor = "            address = self.end('__DATA') if segment['name'] == '__PRELINK_DATA' else self.end('__KLD')"
    path.write_text(replace(path.read_text(), anchor, anchor + """
            if data_deferred and segment['name'] == '__PRELINK_DATA':
                root = self.roots['__DATA']
                address = min(start for start, end in self.occupied
                              if root['va'] <= start < end <= root['va'] + root['size'])
                if address % self.page_size:
                    raise ValueError('Unaligned prelinked data start')""", path))
if hybrid:
    # io_map returns a pointer inside the allocation. Release exactly its full 16 KiB pages.
    path = device / 'package/BootReset.c'
    source = path.read_text()
    start = source.index('static void unmap_all(')
    end = source.index('  memset(m, 0, sizeof *m);', start)
    block = source[start:end]
    if block.count('ml_io_unmap(') != 4:
        raise SystemExit('Unexpected BootReset unmap sites')
    path.write_text(source[:start] + """static void sheng_release(vm_offset_t addr, vm_size_t size) {
  const vm_size_t mask = 16384 - 1;
  ml_io_unmap(addr & ~mask, ((addr & mask) + size + mask) & ~mask);
}
""" + block.replace('ml_io_unmap(', 'sheng_release(') + source[end:])
if native:
    # Keep stock fingerprint firmware local. Allow only its staging subprocess
    # to omit those two files. Keyboard, video and other firmware stay required.
    path = core / 'scripts/build-boot-runtime.py'
    stage = "run(sys.executable, Path(request['device']) / 'scripts/stage-fingerprint-firmware.py', firmware)"
    path.write_text(replace(path.read_text(), stage,
                            stage[:-1] + ", env=dict(os.environ, UNIXNU_ALLOW_MISSING_FIRMWARE='1'))", path))
    # V2 supplies its own Wi-Fi ABI and display, power and Bluetooth hooks.
    sys.exit(0)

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

# QcaBluetooth is single-executor. AWDL publishes only its latest channel-6
# state. Apply it on the Bluetooth worker before processing HCI traffic.
path = device / 'package/BluetoothProbe.cpp'
source = path.read_text()
anchor = 'extern "C" volatile uint32_t native_wifi_stats[29];\n'
source = replace(source, anchor, anchor + '''static uint32_t awdlCoexActive;
extern "C" void sheng_bt_set_awdl_coex(int active) {
    __atomic_store_n(&awdlCoexActive, active != 0, __ATOMIC_RELAXED);
}
''', path)
anchor = '            uint8_t tx[2048];size_t room=qbt_transmit_capacity(bt.core);\n'
path.write_text(replace(source, anchor, '''            qbt_set_wifi_coex(bt.core, __atomic_load_n(&awdlCoexActive, __ATOMIC_RELAXED));
''' + anchor, path))

# Static ARM64e links cannot leave optional imports unresolved. Preserve the
# normal fence path and the absent-hook behaviour for unimplemented PM events.
path = device / 'scripts/build-gop-legacy-display-27.py'
anchor = 'extern "C" void boot_progress_cancel_scanout(void) {}\n'
path.write_text(replace(path.read_text(), anchor, anchor + '''extern "C" {
bool native_adreno_ring_done_lockfree(uint32_t[2], uint32_t *) {return false;}
void sheng_audio_sleep_quiesce(void) {}
void sheng_bt_sleep_quiesce(void) {}
void sheng_battery_charge_limit_refresh(void) {}
void sheng_kb_backlight_apply(uint32_t) {}
void sheng_wifi_awdl_panel_power(int) {}
volatile uint32_t sheng_sched_low_power = 0;
volatile uint32_t sheng_audio_mic_active = 0;
}
''', path))


def wifi_calls(path):
    import re
    text = re.sub(r'/\*.*?\*/|//[^\n]*', '', path.read_text(), flags=re.S)
    return set(re.findall(r'\b(nw_wifi_[A-Za-z0-9_]+)\s*\(', text))


declared = set().union(*(wifi_calls(path) for path in (wifi / 'include').glob('*.h')))
board_calls = set().union(*(wifi_calls(path) for path in (device / 'package').glob('*.cpp')))
if missing := board_calls - declared:
    raise SystemExit('Sheng calls absent from Ath12kWifi headers: ' + ', '.join(sorted(missing)))
print(f'PASS: all {len(board_calls)} board Wi-Fi calls are in the selected driver headers')
