"""TB520FU simulator variant retaining registration by the live framebuffer family.

Only the generated worker changes. The v1 board include, the concrete display,
and the family callback (including its boot-option checks) stay intact.
"""
from hashlib import sha256
import json
import re

import lapis_display as base
import lapis_sim_display as v1
from stage_drivers import BOARD, ROOT, check, once, sha

PROFILE = 'lapis-simulator-display-v2'
PARENT = 'f23f6caf080346be4152978d3b221b6ab6d13dc0030e01044223df9a4ef51609'
START = 'LapisDisplayStart.cpp'
INCLUDE = 'LapisDisplayStart.inc'
DIRECTIVE = '#include "LapisDisplayStart.inc"\n'
BEFORE = '''            if (started) display->registerService();
            else display->detach(provider);'''
AFTER = '            if (!started) display->detach(provider);'
INPUTS = {
    'ci/lapis_display.py': 'cd1cf1e00579f0fd215ea667ec3e7c1a045305a7930c828739b8638783607f29',
    'ci/lapis_sim_display.py': '13690a98c03855925f7e6865c25682662eabe5c533114ec06afef0a46d4f3668',
    'board/tb520fu/drivers/LapisHid.cpp': '63ff86bb8a6eac538e857402f8bf42efa31c98ed71060035faa44084695d4c3c',
}
GENERATED = {**v1.GENERATED, START: 'a6b8f7ac0a876439e90118bf348d7550c467ac4e257620820541f155f4542c96'}
LIFETIME = v1.LIFETIME
container = v1.container
verify_lifetime = v1.verify_lifetime
IDENTITY = sha256(json.dumps([PROFILE, PARENT, INPUTS, GENERATED, LIFETIME],
                             sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def expected():
    lock = ROOT/'manifests/lapis-display.lock.json'
    check(v1.IDENTITY == PARENT and sha(lock) == base.LOCK_SHA and
          all(not (ROOT/n).is_symlink() and sha(ROOT/n) == value for n, value in INPUTS.items()),
          'Different v1 display generator or board source')
    p = json.loads(lock.read_bytes())['profile']
    check(p['files'] == {n: sha(BOARD/n) for n in base.BOARD_FILES} and
          p['base']['registerService'] == 188 and set(LIFETIME) == {0, 1, 7},
          'Unexpected board files or dispatch layout')
    p['generated'].update(GENERATED)
    p.update(profile=PROFILE, lifetime={str(i): s for i, s in LIFETIME.items()},
             container=str(container()).upper())
    return p


def single_registration(start, worker):
    """Expand only the reviewed board include into a private translation unit."""
    p = expected()
    check(sha256(start.encode()).hexdigest() == v1.GENERATED[START] and
          sha256(worker.encode()).hexdigest() == p['files'][INCLUDE],
          'Unrecognized v1 worker source')
    changed = once(worker, BEFORE, AFTER)
    result = once(start, DIRECTIVE, changed)
    check(once(changed, AFTER, BEFORE) == worker and '->registerService(' not in changed and
          changed.count('started=display->start(provider);') == 1 and
          sha256(result.encode()).hexdigest() == GENERATED[START],
          'Unexpected worker delta')
    return result


def stage(gop, out, *, ref=ROOT/'refs/tb710fu', existing=False):
    expected()
    builder, abi = v1.stage(gop, out, ref=ref, existing=existing)
    path = out/START
    path.write_text(single_registration(path.read_text(), (BOARD/INCLUDE).read_text()))
    check(sha(path) == GENERATED[START], 'Different staged worker')
    return builder, abi


def verify_receipt(receipt):
    check(isinstance(receipt, dict) and isinstance(receipt.get('late'), str) and
          re.fullmatch('[a-f0-9]{64}', receipt['late']) and
          receipt == {**expected(), 'late': receipt['late']}, 'Invalid v2 display receipt')


def audit(builder, abi, late, out):
    data = late.read_bytes()
    sections, symbols = builder.object_layout(data)
    entries = builder.object_vtable(data, sections, symbols, base.EXPORTS[0], 483)
    verify_lifetime(entries, abi)
    check(all(entries) and [d for _, d in entries] == [int(d, 16) for _, d in abi['slots']],
          'Unexpected display dispatch discriminators')
    receipt = base.audit(builder, abi, late, out)
    receipt.update(profile=PROFILE, lifetime={str(i): s for i, s in LIFETIME.items()},
                   container=str(container()).upper())
    verify_receipt(receipt)
    return receipt
