"""Wrap the complete latest sheng build in the qualified China boot transport."""
import argparse
import hashlib
from pathlib import Path
import runpy
import struct
import tempfile
import tomllib
import types

DONOR_SHA = 'fd14ea04df173d0e50a57d6068218beb5abc7ba439ef898316c7f50d3aaced86'


def build(args):
    h = runpy.run_path(str(args.helper))
    package = types.ModuleType('cn_transport')
    wrapper = args.helper.resolve().parent.parent / 'package-sheng-cn-boot.py'
    exec(compile(wrapper.read_text(encoding='utf-16'), str(wrapper), 'exec'), package.__dict__)

    _, standard_kernel, payload = package.read_boot(args.standard)
    _, fd, _ = package.transport(standard_kernel)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
        scratch = Path(directory)
        raw = scratch / 'payload.fat'
        with raw.open('xb') as stream:
            for _, plain in h['boot_chunks'](payload):
                stream.write(plain)
        with h['PyFatFS'](str(raw), read_only=True) as volume:
            kernel = volume.readbytes(h['KERNEL'])
            if h['bootstrap_pages'](kernel) != [48, 48] or kernel.count(h['DATA_UUID']) != 1:
                raise ValueError('Latest XNU has an unexpected bootstrap guard or Data binding')
            if volume.readbytes(h['ROOT_POLICY']) != args.root_policy.read_bytes():
                raise ValueError('Latest payload cannot authenticate the installed root image')
            seed = volume.readbytes(h['DATA_SEED'])
            if hashlib.sha256(seed).hexdigest() != h['DATA_SEED_SHA256']:
                raise ValueError('The existing 730 GiB Data seed changed')
            adt = volume.readbytes(h['KERNEL'] + '.adt')
            window = b'darwinboot-memory-size'.ljust(32, bytes(1)) + struct.pack('<IQ', 8, 10 << 30)
            if adt.count(window) != 1:
                raise ValueError('Latest device tree does not declare a 10 GiB window')
            entries = tomllib.loads(volume.readtext('/EFI/UniXNU/unixnu.toml'))['entry']
            normal = next(e for e in entries if e['id'] == 'xnu')['args'].split()
            if (not {'dpu-scanout=2', 'fb-gpu=1'}.issubset(normal) or
                    {'data-reset=1', 'aks-sls=3'} & set(normal)):
                raise ValueError('Unexpected graphics, lockscreen, or initialization arguments')
        firmware = scratch / 'SILICIUM_UEFI.fd'
        firmware.write_bytes(fd)
        if args.output.exists():
            raise ValueError('Use a new output path')
        package.package(args.standard, args.donor, firmware, args.output, DONOR_SHA, 192 << 20)
    _, final_kernel, final_payload = package.read_boot(args.output)
    _, final_fd, _ = package.transport(final_kernel)
    if final_payload != payload or final_fd != fd:
        raise ValueError('China wrapper changed the latest firmware or complete macOS payload')
    print('Readback verified the 10 GiB window, 48-page guard, existing signed root and complete runtime payload.')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('standard', 'donor', 'root-policy', 'helper', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    build(p.parse_args())
