"""Apply the two upstream macOS root-union patches after the Lapis mount implementation.

Origin-Commit: 6ec0bb60d4c0a8f354fd55f3a2a59344b8442b0e
Upstream-Ref: UniXNU/UniXNU@0c1bac3d51a3009dca1708b15a5198f4b43d057a
"""
import json
from pathlib import Path
import subprocess
from lapis_kpi import ROOT,sha,check
from lapis_mount import MOUNT_ID,volumes
from lapis_compat import COMPAT_ID

UNION_ID='941d98ab302a8567ba87cd3915c2da9a30c6515a5157a3409f213fbbfd61f002'
IDENTITY='_native_union_identity'
EVENT=b'unmount(%d) %s retained for shutdown\n\0'


def union_spec():
    path=ROOT/'manifests/lapis-union.lock.json'
    check(sha(path)==UNION_ID,'Changed union source pins')
    cfg=json.loads(path.read_bytes())
    mount=volumes()
    check(cfg['target']==mount['target'] and cfg['source']==mount['source']
          and cfg['previous']==COMPAT_ID and cfg['volumes']==MOUNT_ID
          and len(cfg['steps'])==2 and len(cfg['pre'])==4 and len(cfg['preserve'])==5
          and all(cfg['pre'].get(k,cfg['preserve'].get(k))==v for k,v in mount['post'].items())
          and all(cfg['preserve']['bsd/kern/'+k]==v for k,v in mount['headers'].items()),
          'Different root union prerequisites')
    return cfg


def prepare_union(up,xnu):
    cfg=union_spec()
    def guard(stage):
        for key,h in {**stage,**cfg['preserve']}.items():
            path=xnu/key
            check(path.resolve(strict=True)==path and sha(path)==h,'VFS source mismatch '+key)
    guard(cfg['pre'])
    series=up/cfg['series']
    check(sha(series)==cfg['series_sha256'],'Unexpected profile order')
    lines=series.read_text().splitlines()
    expected=['../xnu-12377/'+Path(step['path']).name for step in cfg['steps']]
    check(lines[14:16]==expected,'Wrong root union series')
    for step in cfg['steps']:
        patch=up/step['path']
        check(patch.resolve(strict=True)==patch and sha(patch)==step['sha256']
              and step['post'].keys()==cfg['pre'].keys(),'Unexpected root union patch')
        for args in (['--check'],[],['--reverse','--check']):
            subprocess.run(['git','-C',xnu,'apply',*args,patch],check=True,timeout=30)
        guard(step['post'])
    print('TB520FU: macOS root union identity and shutdown retained. Data uses normal VFS.',flush=True)
    return UNION_ID


def check_binary(path,symbols):
    check(symbols.count(IDENTITY)==1 and path.read_bytes().count(EVENT)==1,
          'Missing or ambiguous macOS root identity or shutdown handling')
