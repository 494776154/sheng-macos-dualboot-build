"""Add the sheng HyperOS reset action to the firmware's UniXNU menu."""

import hashlib
from pathlib import Path
import sys


core, header = map(Path, sys.argv[1:])
library = core / 'package/UniXNUPkg/Library/UniXNULib'


def update(name, old, new):
    path = library / name
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit(f'{path}: expected one upstream action anchor')
    path.write_text(source.replace(old, new))


if hashlib.sha256(header.read_bytes()).hexdigest() != '7009e5dc3ca30920bd6e20331b0672c28e03b29a1141ba10ddf71b8854b3771a':
    raise SystemExit('Unexpected sheng SPMI helper revision')
(library / header.name).write_bytes(header.read_bytes())
action = Path(__file__).with_name('hyperos-once.c').read_text()
action = action.replace('#include <stdint.h>', '''#define BOOT_RESET_CORE_TYPES
typedef UINT8 uint8_t;
typedef UINT32 uint32_t;''')
(library / 'HyperOsOnce.c').write_text(action)
update('UniXNULib.inf', '  Boot.c\n', '  Boot.c\n  HyperOsOnce.c\n')
update('Internal.h', '  UniXNUActionTools\n', '  UniXNUActionTools,\n  UniXNUActionHyperOs\n')
update('Config.c', '      Entry->Action = UniXNUActionTools;\n', '''      Entry->Action = UniXNUActionTools;
    } else if (AsciiStrCmp (Action, "hyperos") == 0) {
      Entry->Action = UniXNUActionHyperOs;
''')
update('Boot.c', '#include <Protocol/UniXNULoader.h>\n', '''#include <Protocol/UniXNULoader.h>

EFI_STATUS EFIAPI HyperOsOnce (EFI_HANDLE Image, EFI_SYSTEM_TABLE *SystemTable);
''')
update('Boot.c', '    case UniXNUActionReset:\n', '''    case UniXNUActionHyperOs:
      return HyperOsOnce (NULL, gST);
    case UniXNUActionReset:
''')
