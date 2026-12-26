"""Build and verify a 26C62 root-only image. No Data volume or GPT is created."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

core, device, target = map(Path, sys.argv[1:])
sys.path.insert(0, str(core / 'scripts'))
from unixnu import userdata
from unixnu.cli import parser
from unixnu.config import Context
from unixnu.ipsw import Ipsw
from unixnu.util import sha256_file

profile = 'macos-27.3-26C62'
ctx = Context(parser().parse_args(['release', '-D', str(device), '--os', profile]))
if ctx.work != target or ctx.board['ipsw']['build'] != '26C62':
    raise SystemExit('Unexpected resolved profile or work directory')
source = Ipsw(ctx)
windows = ctx.board['userdata']['windows']
if [w['name'] for w in windows] != ['OS', 'SystemOS', 'App']:
    raise SystemExit('Expected all three system volumes')
policies = ctx.work / 'policies'
ctx.tree.mkdir(parents=True, exist_ok=True)
args = [sys.executable, str(core / 'scripts/make-root-policies.py'),
        '--tree', str(ctx.tree), '--output', str(policies)]
with tempfile.TemporaryDirectory(dir=ctx.work) as tmp:
    for w in windows:
        name = w['name']
        path = Path(tmp) / (name + '.raw')
        dmg = source.disk_image(w['component'])
        size = userdata.image_size(dmg)
        with path.open('xb') as out:
            for block in userdata.disk_blocks(dmg, size):
                out.write(block)
        spec = ctx.board['root']
        if path.stat().st_size != size or sha256_file(path) != spec[name.lower() + '_image_sha256']:
            raise SystemExit('Source disk mismatch: ' + name)
        args.extend(['--window', f"{name}={path}:{spec[name.lower() + '_volume_uuid']}"])
    subprocess.run(args, check=True)
ctx.args.object = []
for w in windows:
    name = w['name']
    hashes = ctx.tree / 'build' / ('verified-root-' + name) / 'hashes.bin'
    ctx.args.object.append(f'{name}.vroot={hashes}')
image = userdata.build(ctx)
report = userdata.paths(ctx)[2]
record = json.loads(report.read_text())
if image.stat().st_size != record['image_bytes'] or record['image_bytes'] >= 39700328448:
    raise SystemExit('Root size check failed')
for w, obj in zip(record['windows'], record['objects'], strict=True):
    name = w['name']
    if (w['sha256'] != ctx.board['root'][name.lower() + '_image_sha256']
            or obj['name'] != name + '.vroot' or obj['size'] != (w['size'] // 4096) * 32):
        raise SystemExit('Root image verification failed: ' + name)
# This update ships only boot. All three system volumes and all three block
# tables must match the existing 26C62 image byte for byte.
if record['image_sha256'] != 'ec7039b0c6effc8f0d0943ffba25b90f8fde5aab9ce0dedc446bea4872fdcb7e':
    raise SystemExit('26C62 system image differs from installed base')
record.pop('flash_command', None)
record.pop('userdata_bytes', None)
record['target_partition'] = 'linux'
record['profile'] = profile
report.with_name('unixnu-root.json').write_text(json.dumps(record, indent=2) + '\n')
print('PASS: 26C62 verified system windows + tables ready')
