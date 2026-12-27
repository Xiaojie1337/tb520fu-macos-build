"""Stage the authenticated TB520FU 4K memory layout in an isolated XNU tree."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
IDENTITY='5a2ac60d32b3614b356d1d65e5c28d189e15906a374653cee64b22a3a8106ade'


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check(value,message):
    if not value:
        raise ValueError(message)


def geometry_spec():
    lock=ROOT/'manifests/lapis-geometry.lock.json'
    check(sha(lock)==IDENTITY,'TB520FU geometry lock mismatch')
    spec=json.loads(lock.read_bytes())
    source=json.loads((ROOT/'manifests/baseline.lock.json').read_bytes())
    check(spec['target']=='TB520FU_PRC' and spec['source']==source['sources']['UniXNU/UniXNU']
          and spec['reference']=='4c507c15b5932aa0f6319bbe3704688d684a1dbd'
          and len(spec['patches'])==11,'Unexpected TB520FU geometry source')
    return spec


def prepare_geometry(up,xnu):
    spec=geometry_spec()
    files={}
    for step in spec['patches']:
        patch={'upstream':up,'board':ROOT}[step['from']]/step['file']
        check(sha(patch)==step['sha256'],'Geometry patch changed: '+patch.name)
        for rel,(before,after) in step['files'].items():
            check(sha(xnu/rel)==before,'Geometry preimage changed: '+rel)
            files[rel]=after
        for flags in (['--check'],[],['--check','--reverse']):
            subprocess.run(['git','-C',xnu,'apply',*flags,patch],check=True)
        for rel,(_,after) in step['files'].items():
            check(sha(xnu/rel)==after,'Geometry postimage changed: '+rel)
    check(len(files)==17 and all(sha(xnu/f)==v for f,v in files.items()),'Unexpected memory layout')
    # Reservation is enforced in XNU, separately from the translation-size constants.
    cpu=(xnu/'osfmk/arm64/machine_routines.c').read_text()
    check(all(cpu.count(token)==1 for token in ('static const struct vm_reserved_region vm_reserved_regions[]',
          '.vmrr_addr = MACH_VM_MIN_GPU_CARVEOUT_ADDRESS', '.vmrr_addr = _COMM_PAGE64_NESTING_START',
          '.vmrr_size = _COMM_PAGE64_NESTING_SIZE')), 'Missing commpage or GPU reservation')
    print('TB520FU 4K layout: verified 17 files and original VM reservations',flush=True)
    return IDENTITY
