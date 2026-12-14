"""Provision an empty login password in a copy of the sheng installation seed."""
import contextlib
import hashlib
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile

SIZE = 730 << 30
SEED_HASH = '796aa039919834032aeb20724447346d193dd1f9548333c0c9dc7925d9508417'
VOLUME_UUID = '2F830E08-150C-4F4E-B92B-B456FB71E467'
ACCOUNT = 'private/var/db/dslocal/nodes/Default/users/unixnu.plist'
LOGIN = 'Library/Preferences/com.apple.loginwindow.plist'
KCPASSWORD = 'private/etc/kcpassword'
# The auto-login credential format XORs the NUL-terminated password and its padding.
EMPTY_KCPASSWORD = bytes.fromhex('7d895223d2bcddeaa3b91f7d')


def command(*args):
    return subprocess.check_output(args)


def password_record(path):
    account = plistlib.loads(path.read_bytes())
    if account.get('name') != ['unixnu'] or account.get('uid') != ['501']:
        raise ValueError('Expected the sheng seed administrator')
    shadow = plistlib.loads(account['ShadowHashData'][0])
    if list(shadow) != ['SALTED-SHA512-PBKDF2']:
        raise ValueError('Unexpected administrator authentication format')
    return account, shadow


def empty_hash(record):
    return hashlib.pbkdf2_hmac('sha512', b'', record['salt'], record['iterations'],
                               len(record['entropy']))


def configure(mount):
    path = mount / ACCOUNT
    account, shadow = password_record(path)
    password = shadow['SALTED-SHA512-PBKDF2']
    password['entropy'] = empty_hash(password)
    account['ShadowHashData'] = [plistlib.dumps(shadow, fmt=plistlib.FMT_BINARY)]
    path.write_bytes(plistlib.dumps(account, fmt=plistlib.FMT_BINARY))

    path = mount / LOGIN
    login = plistlib.loads(path.read_bytes())
    if login.get('autoLoginUser') != 'unixnu':
        raise ValueError('Expected existing unixnu automatic login')
    login['autoLoginUserScreenLocked'] = False
    path.write_bytes(plistlib.dumps(login, fmt=plistlib.FMT_BINARY))
    (mount / KCPASSWORD).write_bytes(EMPTY_KCPASSWORD)


def verify(mount):
    _, shadow = password_record(mount / ACCOUNT)
    password = shadow['SALTED-SHA512-PBKDF2']
    login = plistlib.loads((mount / LOGIN).read_bytes())
    if (password['entropy'] != empty_hash(password)
            or login.get('autoLoginUser') != 'unixnu'
            or login.get('autoLoginUserScreenLocked') is not False
            or (mount / KCPASSWORD).read_bytes() != EMPTY_KCPASSWORD):
        raise ValueError('Passwordless administrator or automatic login failed readback')


@contextlib.contextmanager
def mount_seed(raw, mount, grow, container_uuid, readonly=False):
    flags = ['-readonly'] if readonly else []
    attached = plistlib.loads(command('hdiutil', 'attach', *flags,
                                     '-imagekey', 'diskimage-class=CRawDiskImage',
                                     '-nomount', '-nobrowse', '-plist', raw))
    store, reference = grow.attached_devices(attached)
    try:
        container = grow.wait_for_container(store, container_uuid, reference=reference)
        listing = plistlib.loads(command('diskutil', 'apfs', 'list', '-plist', container))
        entries = [entry for entry in listing['Containers']
                   if entry.get('ContainerReference') == container]
        if len(entries) != 1 or len(entries[0].get('Volumes', [])) != 1:
            raise ValueError('Expected a one-volume APFS installation seed')
        disk = entries[0]['Volumes'][0]['DeviceIdentifier']
        if not re.fullmatch(r'disk[0-9]+s[0-9]+', disk):
            raise ValueError('Unexpected APFS volume identifier')
        volume = plistlib.loads(command('diskutil', 'info', '-plist', disk))
        if volume.get('VolumeUUID', '').upper() != VOLUME_UUID:
            raise ValueError('Data UUID must match the installed kernel')
        options = ['readOnly'] if readonly else []
        command('diskutil', 'mount', *options, '-mountPoint', mount, disk)
        info = plistlib.loads(command('diskutil', 'info', '-plist', disk))
        if info.get('MountPoint') != str(mount):
            raise ValueError('Unexpected APFS mount path')
        yield mount
    finally:
        command('hdiutil', 'detach', store)


def main(source, output, tools_dir):
    sys.path.insert(0, str(tools_dir / 'scripts'))
    import seed_data_grow as grow
    from packed_ramdisk import pack, regions
    if os.geteuid() != 0 or output.exists():
        raise ValueError('Run as root and use a new seed output path')
    blob = source.read_bytes()
    logical, extents = regions(blob)
    if logical != SIZE or hashlib.sha256(blob).hexdigest() != SEED_HASH:
        raise ValueError('Expected the verified 730 GiB seed')
    import uuid
    container_uuid = str(uuid.UUID(bytes=bytes(extents[0][1][72:88])))
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='passwordless-data-') as scratch:
        folder = Path(scratch).resolve()
        raw = folder / 'seed.raw'
        point = folder / 'mount'
        point.mkdir()
        with raw.open('xb') as stream:
            stream.truncate(logical)
            for offset, data in extents:
                stream.seek(offset)
                stream.write(data)
        with mount_seed(raw, point, grow, container_uuid) as volume:
            configure(volume)
        with mount_seed(raw, point, grow, container_uuid, readonly=True) as volume:
            verify(volume)
        metadata = pack(raw, output)
    if metadata['bytes'] != SIZE:
        raise ValueError('Packed installation seed changed capacity')
    os.chown(output, int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID']))
    print('Readback verified 730 GiB APFS, existing volume UUID, empty password hash and auto-login')


if __name__ == '__main__':
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
