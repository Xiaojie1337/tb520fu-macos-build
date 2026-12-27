"""Stage the audited, real VFS and DLIL subset of the Darwin 26 KPI."""
from pathlib import Path
import hashlib
import json
import subprocess

ROOT=Path(__file__).resolve().parents[1]
KPI_ID='dae913fa06c189dfd3d5072612af3b777373595bb6c67dc4932b77216d6b49c5'
EXPORTS=['_cluster_update_range_with_callback','_vfs_context_ignores_content_protection',
         '_vfs_context_is_strict_content_protection','_vnodeop_desc_name','_ifnet_enable_synchronous_input']


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(condition,detail):
    if not condition:
        raise ValueError(detail)


def spec():
    lock=ROOT/'manifests/lapis-vfs-net.lock.json'
    check(sha(lock)==KPI_ID,'VFS and DLIL manifest changed')
    info=json.loads(lock.read_bytes())
    baseline=json.loads((ROOT/'manifests/baseline.lock.json').read_bytes())
    check(info['source']==baseline['sources']['UniXNU/UniXNU'] and info['target']=='TB520FU_PRC'
          and list(info['include'])==['bsd/sys/ubc.h','bsd/vfs/vfs_cluster.c']
          and len(info['files'])==12 and len(info['upstream'])==2,'Unexpected KPI source set')
    return info


def prepare_kpi(up,xnu):
    info=spec()
    def stage(p,digest,include=()):
        check(sha(p)==digest,'Unexpected KPI patch '+p.name)
        for flags in (['--check'],[],['--reverse','--check']):
            subprocess.run(['git','-C',xnu,'apply',*flags,*['--include='+f for f in include],p],check=True)
    for path,(before,_) in info['files'].items():
        check(sha(xnu/path)==before,'KPI preimage changed '+path)
    for patch,digest in info['upstream'].items():
        stage(up/patch,digest,info['include'])
    for f,(_,post) in info['include'].items():
        check(sha(xnu/f)==post,'Unexpected APFS callback source '+f)
    stage(ROOT/info['board']['file'],info['board']['sha256'])
    for path,(_,after) in info['files'].items():
        check(sha(xnu/path)==after,'KPI result changed '+path)
    exports=sum(((xnu/'config'/file).read_text().splitlines()
                  for file in ['Private.exports','BSDKernel.exports']),[])
    check(all(exports.count(n)==1 for n in EXPORTS),'Missing or duplicate VFS / networking export')
    print('TB520FU: 5 VFS and DLIL interfaces, verified 12 files',flush=True)
    return KPI_ID
