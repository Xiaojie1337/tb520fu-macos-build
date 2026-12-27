"""Stage reviewed public service interfaces. Do not replace a missing security monitor."""
from pathlib import Path
import json
import subprocess

from lapis_kpi import ROOT,check,spec,sha,KPI_ID

SERVICE_ID='2d716a377c7aa499c6f301220ec82470752e6bcd1575a771b61ba3b458df2131'
SERVICES=['_csblob_get_cdhash_with_length','_query_trust_cache_with_length',
          '_set_compilation_service_cdhash_with_length','_match_compilation_service_cdhash_with_length',
          '_image4_v2_interface_register']


def service_spec():
    lock=ROOT/'manifests/lapis-service-abi.lock.json'
    check(sha(lock)==SERVICE_ID,'Unexpected kernel service lock')
    info=json.loads(lock.read_bytes())
    check(info['source']==spec()['source'] and info['target']=='TB520FU_PRC' and
          info['vfs_net']==KPI_ID and len(info['files'])==11 and len(info['include'])==5,
          'Unexpected kernel service inputs')
    return info


def prepare_services(up,xnu):
    info=service_spec()
    def apply(file,expected,files=()):
        check(sha(file)==expected,'Changed service input '+file.name)
        for flags in (['--check'],[],['--reverse','--check']):
            subprocess.run(['git','-C',xnu,'apply',*flags,*['--include='+p for p in files],file],check=True)
    for name,(before,_) in info['files'].items():
        f=xnu/name
        check(not f.is_symlink() and (not f.exists() if before is None else sha(f)==before),
              'Service preimage changed '+name)
    src='patches/xnu-12377/darwin26-kpi.patch'
    apply(up/src,spec()['upstream'][src],info['include'])
    for f,value in info['include'].items():
        check(sha(xnu/f)==value,'Wrong service ABI patch '+f)
    apply(ROOT/info['board']['file'],info['board']['sha256'])
    for f,(_,expected) in info['files'].items():
        check(sha(xnu/f)==expected,'Unexpected service adapter '+f)
    exports=sum(((xnu/'config'/file).read_text().splitlines()
                 for file in ('Libkern.exports','Private.exports')),[])
    check(all(exports.count(n)==1 for n in SERVICES),'Unexpected service exports')
    trust=(xnu/'bsd/kern/kern_trustcache.c').read_text()
    check(trust.count('if (query_type >= kTCQueryTypeTotal) {')==1 and
          'if (cdhash != NULL && cdhash_length != kTCEntryHashSize)' in trust,
          'Missing original type or length checks')
    print('TB520FU: checked five kernel service definitions against the locked source',flush=True)
    return SERVICE_ID
