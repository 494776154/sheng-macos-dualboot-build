"""Check FDT handoff and fallback using host-compiled code."""
import ctypes
import struct
import sys


def cells(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def tree(with_end=True):
    names = b'linux,initrd-start\0linux,initrd-end\0'
    structure = cells(1) + bytes(4) + cells(1) + b'chosen\0\0'
    structure += cells(3, 8, 0) + struct.pack('>Q', 0xC3000000)
    if with_end:
        structure += cells(3, 8, 19) + struct.pack('>Q', 0xC4000000)
    structure += cells(2, 2, 9)
    return ctypes.create_string_buffer(
        cells(0xD00DFEED, 56 + len(structure) + len(names), 56, 56 + len(structure),
              40, 17, 16, 0, len(names), len(structure)) + bytes(16) + structure + names)


library = ctypes.CDLL(sys.argv[1])
prepare = library.PickerPrepare
prepare.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
prepare.restype = ctypes.c_size_t
params = (ctypes.c_uint64 * 6)(0, 0, 4096, 0x301000, 0x4980000, 0x4C82000)
base = 0xAA000000
ok = tree()
assert prepare(ok, base, params) == base + 4096
assert struct.pack('>Q', base + params[3]) in ok.raw
assert struct.pack('>Q', base + params[3] + params[4]) in ok.raw
bad = tree(False)
before = bad.raw
assert prepare(bad, base, params) == 0 and bad.raw == before
overlap = tree()
before = overlap.raw
assert prepare(overlap, 0xA7100000, params) == 0 and overlap.raw == before
print('FDT initrd change and two safe fallbacks passed.')
