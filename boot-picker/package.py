"""Build a sheng test boot image from the stock Android boot and a UniXNU image."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import struct
import tempfile
import tomllib
import types

PAGE = 4096
LIMIT = 192 << 20
FD_BASE = 0xA7100000
FD_SIZE = 3 << 20
STOCK_SHA = 'd76b763a949a1a6664418d027c5a89305bb27e9262775624a4d6fc8a92220fb6'
MENU = '/EFI/UniXNU/unixnu.toml'
ANDROID_EFI = '/EFI/UniXNU/HyperOS.efi'
PARAMS = b'SHENGPK1'


def align(size, unit=PAGE):
    return (size + unit - 1) // unit * unit


def sha(data):
    return hashlib.sha256(data).hexdigest()


def boot_image(path):
    raw = path.read_bytes()
    if not PAGE <= len(raw) <= LIMIT or raw[:8] != b'ANDROID!':
        raise ValueError('Expected an Android boot image inside the 192 MiB partition')
    kernel_size, ramdisk_size = struct.unpack_from('<II', raw, 8)
    if struct.unpack_from('<I', raw, 40)[0] != 4:
        raise ValueError('Expected the stock Android v4 format')
    start = PAGE + align(kernel_size)
    if not kernel_size or start + ramdisk_size > len(raw):
        raise ValueError('Android boot image is truncated')
    return raw, raw[:PAGE], raw[PAGE:PAGE + kernel_size], raw[start:start + ramdisk_size]


def branch(place, target):
    step = target - place
    if step % 4 or not -(1 << 27) <= step < 1 << 27:
        raise ValueError('ARM64 branch is out of range')
    return 0x14000000 | ((step >> 2) & 0x03ffffff)


def android_entry(image):
    for at in (0, 4):
        word = struct.unpack_from('<I', image, at)[0]
        if word & 0xfc000000 == 0x14000000:
            imm = word & 0x03ffffff
            imm -= (imm & 0x02000000) << 1
            target = at + 4 * imm
            if 64 <= target < len(image):
                return target
    raise ValueError('Stock ARM64 kernel entry branch was not recognized')


def menu_payload(m, payload, folder, data_seed=None, gl_vt=False, kernel_dir=None):
    path = folder / 'menu.fat'
    with path.open('xb') as f:
        for _, plain in m['boot_chunks'](payload):
            f.write(plain)
    with m['PyFatFS'](str(path)) as fs:
        before = m['volume_digests'](fs)
        body = fs.readbytes(MENU)
        config = tomllib.loads(body.decode())
        if config['boot']['default'] != 'xnu' or ANDROID_EFI in before:
            raise ValueError('Expected a standard macOS payload without the Android menu')
        body, defaults = re.subn(rb'(?m)^default\s*=\s*"xnu"[ \t]*(?=\r?$)', b'default = "hyperos"', body)
        body, timeouts = re.subn(rb'(?m)^timeout\s*=\s*[0-9]+[ \t]*(?=\r?$)', b'timeout = 15', body)
        body, titles = re.subn(rb'(?m)^title\s*=\s*"Boot"[ \t]*(?=\r?$)', b'title = "macOS"', body)
        if (defaults, timeouts, titles) != (1, 1, 1):
            raise ValueError('Expected one default, timeout, and macOS title')
        entry = b'[[entry]]\nid = "hyperos"\ntitle = "HyperOS"\ntype = "action"\naction = "hyperos"\n\n'
        body = body.replace(b'[[entry]]', entry + b'[[entry]]', 1)
        if gl_vt:
            normal = config['entry'][0]
            args = normal['args'].split()
            if (normal['id'] != 'xnu' or not {'window-auto=0', 'dpu-scanout=2'} <= set(args)
                    or any(arg.startswith('vt-paravirt=') for arg in args)
                    or before[m['DATA_SEED']].hex() != m['DATA_SEED_SHA256'] or data_seed is not None):
                raise ValueError('Expected the installed 730 GiB profile and fixed display settings')
            expected = tomllib.loads(body.decode())
            body = body.replace(b'window-auto=0 ', b'window-auto=0 vt-paravirt=0 ', 1)
            expected['entry'][1]['args'] = normal['args'].replace('window-auto=0 ', 'window-auto=0 vt-paravirt=0 ', 1)
            if 'vt-paravirt=0' not in expected['entry'][1]['args'].split() or tomllib.loads(body.decode()) != expected:
                raise ValueError('VT override must affect only the normal macOS entry')
            if kernel_dir is None:
                kernel = fs.readbytes(m['KERNEL'])
            else:
                kernel = (kernel_dir / 'kernel/kernel.macho').read_bytes()
                record = json.loads((kernel_dir / 'kernel/kernel.json').read_text())
                policy = (kernel_dir / 'tree/build/sheng-source-storage/root-policies.bin').read_bytes()
                if (record['candidate_sha256'] != sha(kernel)
                        or record['adreno_abi_sha256'] != '055e552912dc5ca9da76e8ad3fbe6eabbe0adf05364bb9611dc4c7790ab2a4b0'
                        or policy != fs.readbytes(m['ROOT_POLICY'])):
                    raise ValueError('Kernel digest, GPU ABI or signed root policy mismatch')
                offset = struct.unpack_from('<Q', policy, 32)[0] + 120
                if not any(hashlib.sha256(kernel[p.start():p.start()+395]).digest() == policy[offset:offset+32]
                           for p in re.finditer(b'VROOTKEY', kernel)):
                    raise ValueError('Kernel lacks the installed trust anchor')
            old, new = b'\0IOGLBundleName\0', b'\0IOGLBundleTest\0'
            if (kernel.count(old) != 1 or new in kernel
                    or abs(kernel.index(old) - kernel.index(b'AppleMetalOpenGLRenderer')) >= 128
                    or m['bootstrap_pages'](kernel) != [48, 48] or kernel.count(m['DATA_UUID']) != 1):
                raise ValueError('Unexpected GL property, bootstrap page count or Data binding')
            kernel = kernel.replace(old, new)
            if kernel_dir is not None:
                fs.remove(m['KERNEL'])
                fs.writebytes(m['KERNEL'], kernel)
            else:
                with fs.openbin(m['KERNEL'], 'r+') as stream:
                    stream.write(kernel)
            before[m['KERNEL']] = hashlib.sha256(kernel).digest()
        result = tomllib.loads(body.decode())
        entries = {item['id']: item for item in result['entry']}
        if ('data-reset' in entries['xnu'].get('args', '')
                or entries.get('install', {}).get('confirm_args') != ['data-reset=1']):
            raise ValueError('Data initialization is allowed only through its explicit confirmation')
        fs.remove(MENU)
        fs.writebytes(MENU, body)
        if data_seed is not None:
            seed = m['passwordless_seed'](data_seed)
            fs.remove(m['DATA_SEED'])
            fs.writebytes(m['DATA_SEED'], seed)
            before[m['DATA_SEED']] = hashlib.sha256(seed).digest()
    before[MENU] = hashlib.sha256(body).digest()
    with m['PyFatFS'](str(path), read_only=True) as fs:
        if m['volume_digests'](fs) != before:
            raise ValueError('Unexpected change in macOS kernel, ADT, or Data files')
    _, total, unit, count = struct.unpack_from('<8sQII', payload)
    out = bytearray(payload[:24] + bytes(8 * count))
    codec = m['efi_compressor']
    with path.open('rb') as f:
        for index, (compressed, plain) in enumerate(m['boot_chunks'](payload)):
            chunk = f.read(unit)
            if len(chunk) != len(plain):
                raise ValueError('FAT image length changed')
            if chunk != plain:
                compressed = codec.EfiCompress(chunk, len(chunk))
                if codec.EfiDecompress(compressed, len(compressed)) != chunk:
                    raise ValueError('EFI chunk failed round-trip readback')
            struct.pack_into('<II', out, 24 + index * 8, len(out), len(compressed))
            out.extend(compressed)
            out.extend(bytes(-len(out) % 8))
        if f.read(1) or total != path.stat().st_size:
            raise ValueError('Unexpected trailing FAT data')
    return out


def build(args):
    raw, stock_header, original, ramdisk = boot_image(args.stock)
    if sha(raw) != (args.stock_sha256 or STOCK_SHA):
        raise ValueError('Stock boot does not match the explicitly selected HyperOS build')
    nested = 20 if original.startswith(b'UNCOMPRESSED_IMG') else 0
    linux = original[nested:]
    if linux[56:60] != b'ARMd':
        raise ValueError('Stock HyperOS must carry an uncompressed ARM64 kernel')
    entry = android_entry(linux)
    shim = bytearray(args.shim.read_bytes())
    if not 56 <= len(shim) <= 16 * PAGE or shim[8:16] != PARAMS or any(shim[16:56]):
        raise ValueError('Unexpected sheng picker executable or parameter table')
    helper = runpy.run_path(str(args.repack_helper))
    wrapper_path = args.repack_helper.resolve().parent.parent / 'package-sheng-cn-boot.py'
    wrapper = types.ModuleType('boot')
    exec(compile(wrapper_path.read_text(encoding='utf-16'), str(wrapper_path), 'exec'), wrapper.__dict__)
    _, _, mac_payload = wrapper.read_boot(args.macos)
    fd = args.firmware.read_bytes()
    if len(fd) != FD_SIZE or fd[40:44] != b'_FVH':
        raise ValueError('Expected the 3 MiB sheng firmware with the HyperOS menu action')
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        payload = menu_payload(helper, mac_payload, Path(tmp), args.data_seed, args.gl_vt, args.kernel_dir)

    stub_start = align(max(len(linux), struct.unpack_from('<Q', linux, 16)[0]))
    fd_start = stub_start + align(len(shim))
    data_start = fd_start + len(fd)
    image_end = align(data_start + len(payload)) + 2 * PAGE
    if image_end > LIMIT:
        raise ValueError('Combined kernel is invalid or too large')
    struct.pack_into('<q4Q', shim, 16, entry - stub_start, fd_start - stub_start,
                     data_start - stub_start, len(payload), image_end - stub_start)

    combined = bytearray(image_end)
    combined[:len(linux)] = linux
    combined[stub_start:stub_start + len(shim)] = shim
    combined[fd_start:data_start] = fd
    combined[data_start:data_start + len(payload)] = payload
    struct.pack_into('<I', combined, 0, branch(0, stub_start))
    struct.pack_into('<Q', combined, 16, align(image_end, 2 << 20))
    struct.pack_into('<I', combined, 60, 0)

    # The old PE offset and ABL load size are the only header data changed
    # beside the entry instruction. Everything after the ARM64 header stays stock.
    if combined[64:len(linux)] != linux[64:]:
        raise ValueError('Original Android kernel body changed')
    prefix = bytearray(original[:nested])
    if nested:
        struct.pack_into('<I', prefix, 16, len(combined))
    header = bytearray(stock_header)
    struct.pack_into('<I', header, 8, nested + len(combined))
    struct.pack_into('<I', header, 44, 0)
    length = PAGE + align(nested + len(combined)) + align(len(ramdisk))
    if length > LIMIT:
        raise ValueError('Combined boot image exceeds 192 MiB')
    with args.output.open('xb') as out:
        out.write(header)
        out.write(prefix)
        out.write(combined)
        out.write(bytes(-out.tell() % PAGE))
        out.write(ramdisk)
        out.write(bytes(-out.tell() % PAGE))

    final, _, final_kernel, final_ramdisk = boot_image(args.output)
    if final_ramdisk != ramdisk or final_kernel[nested:] != combined or len(final) != length:
        raise ValueError('Boot image readback did not preserve Android and macOS payloads')
    print(f'{args.output}  {len(final)} bytes  SHA-256 {sha(final)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stock', type=Path, required=True)
    parser.add_argument('--stock-sha256', help='explicit SHA-256 for a different stock HyperOS boot')
    parser.add_argument('--macos', type=Path, required=True)
    parser.add_argument('--shim', type=Path, required=True)
    parser.add_argument('--firmware', type=Path, required=True)
    parser.add_argument('--repack-helper', type=Path, required=True)
    parser.add_argument('--data-seed', type=Path, help='optional verified 730 GiB setup seed')
    parser.add_argument('--gl-vt', action='store_true', help='preserve the tested 48-page GL/VT compatibility settings')
    parser.add_argument('--kernel-dir', type=Path, help='extracted Codemagic kernel artifact for the installed GL/VT payload')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.kernel_dir and (not args.gl_vt or sha(args.macos.read_bytes()) != '5955e538e2e726751d952e9b7526ed1f805fe6cbb76bfb958c022fb02ea4a506'):
        parser.error('--kernel-dir requires --gl-vt and the verified fixed-window payload')
    build(args)
