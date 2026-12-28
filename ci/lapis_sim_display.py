"""Local TB520FU display variant for simulation. Keep the r16 generator reproducible."""
import json
import re
from hashlib import sha256
from uuid import UUID

import lapis_display as base
from stage_drivers import BOARD, ROOT, check, once, sha

# The live abstract class does not implement deletion. OSObject::free calls
# getMetaClass()->instanceDestructed() and delete this. Both must correspond
# to the concrete class whose constructor was called. Keep the family free()
# call so work-loop and framebuffer teardown still run.
LIFETIME = {0: '__ZN19NativeLegacyDisplayD1Ev',
            1: '__ZN19NativeLegacyDisplayD0Ev',
            7: '__ZNK19NativeLegacyDisplay12getMetaClassEv'}
PROFILE = 'lapis-simulator-display-v1'
GENERATED = {
    'NativeLegacyDisplay.cpp': '2c0bafaedab1388b12cde5a3a2bbce51b30ec238708443eb0c8f507403aa07af',
    'LapisDisplayStart.cpp': 'd229e43626a9f69eaccffea8ca1336d998bc3f5c6ecf872bede7a2aae5e77d9b',
}
IDENTITY = sha256(json.dumps([PROFILE,base.LOCK_SHA,GENERATED,LIFETIME],
                             sort_keys=True,separators=(',',':')).encode()).hexdigest()


def container():
    header = (BOARD/'LapisBoard.h').read_text()
    text, = re.findall(r'^#define LAPIS_DISPLAY_CONTAINER "([A-F0-9-]+)"$', header, re.M)
    parsed = UUID(text)
    check(str(parsed).upper() == text and parsed.version == 5, 'Bad board display UUID')
    for name in ('LapisConsole.cpp', 'LapisHid.cpp'):
        code = (BOARD/name).read_text()
        for key in ('kUSBContainerID', 'displayUUID'):
            check(code.count('setProperty("'+key+'",LAPIS_DISPLAY_CONTAINER)') == 1,
                  'Different display pairing in '+name)
    return parsed


def framebuffer(source):
    # Only the screen identifier is a board constant. Neither /chosen nor its
    # chip identifiers participate in local panel pairing.
    start = source.index('    static void containerID(uint8_t uuid[16]) {')
    end = source.index('    bool publishDisplayContainer', start)
    values = ','.join(f'0x{b:02x}' for b in container().bytes)
    code = once(source, source[start:end], '''    static void containerID(uint8_t uuid[16]) {
        // One built-in panel. The console and digitizer use the same board value.
        static const uint8_t panel[16]={'''+values+'''};
        memcpy(uuid,panel,sizeof(panel));
    }
''')
    check('unique-chip-id' not in code and code.count('containerID(') == 3 and
          'strcmp(text,LAPIS_DISPLAY_CONTAINER)' in code and
          '!lapisDisplayEDID(edid,sizeof(edid),u)' in code and
          '!setProperty("IOMFBUUID",text)' in code, 'Inconsistent display identity')
    return code


def dispatcher(source):
    cases = ''.join('    case '+str(slot)+': // '+name+'\n' for slot, name in LIFETIME.items())
    code = once(source, '    case TB710FU_GOP_SLOT_START:', cases+'    case TB710FU_GOP_SLOT_START:')
    return once(code, 'legacy + 6 base overrides', 'legacy + 6 base + 3 lifecycle overrides')


def verify_lifetime(entries, abi):
    check(len(entries) == len(abi['slots']) == 483, 'Bad display method count')
    for i, name in LIFETIME.items():
        check(entries[i] == (name, int(abi['slots'][i][1], 16)), 'Wrong concrete method at '+str(i))


def stage(gop, out, *, ref=ROOT/'refs/tb710fu', existing=False):
    """Stage into a fresh build directory, never into the cached or reference trees."""
    check(not out.exists() or (existing and out.is_dir() and not out.is_symlink() and
          all(not (out/n).exists() and not (out/n).is_symlink()
              for n in (*base.OBJECTS, 'OriginalLegacyFramebufferABI.h', 'GopDisplayTraits.h'))),
          'Use a fresh display simulation directory')
    builder, abi = base.stage(ref, gop, out)
    lock = ROOT/'manifests/lapis-display.lock.json'
    check(sha(lock) == base.LOCK_SHA, 'Different r16 inputs')
    profile = json.loads(lock.read_bytes())['profile']
    check(profile['files'] == {n: sha(BOARD/n) for n in base.BOARD_FILES}, 'Board input changed')
    for name, transform in ((base.OBJECTS[0], framebuffer), (base.OBJECTS[2], dispatcher)):
        p = out/name
        check(sha(p) == profile['generated'][name], 'Unexpected r16 display source '+name)
        p.write_text(transform(p.read_text()))
        check(sha(p) == GENERATED[name], 'Unexpected simulator output '+name)
    return builder, abi


def verify_receipt(receipt):
    lock = ROOT/'manifests/lapis-display.lock.json'
    check(sha(lock) == base.LOCK_SHA, 'Unrecognized r16 display lock')
    expected = json.loads(lock.read_bytes())['profile']
    check(expected['files'] == {n: sha(BOARD/n) for n in base.BOARD_FILES},
          'Different board display inputs')
    expected['generated'].update(GENERATED)
    expected.update(profile=PROFILE, lifetime={str(i): n for i, n in LIFETIME.items()},
                    container=str(container()).upper())
    check({k:v for k,v in receipt.items() if k!='late'} == expected and
          re.fullmatch('[0-9a-f]{64}', receipt.get('late','')), 'Invalid simulator display receipt')


def audit(builder, abi, late, out):
    data = late.read_bytes()
    sections, symbols = builder.object_layout(data)
    entries = builder.object_vtable(data, sections, symbols, base.EXPORTS[0], 483)
    verify_lifetime(entries, abi)
    receipt = base.audit(builder, abi, late, out)
    receipt.update(profile=PROFILE, lifetime={str(i): n for i, n in LIFETIME.items()},
                   container=str(container()).upper())
    verify_receipt(receipt)
    return receipt
