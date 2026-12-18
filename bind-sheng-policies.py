"""Restore the installed macOS signed root headers, never a signing key."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys

device = Path(sys.argv[1])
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
