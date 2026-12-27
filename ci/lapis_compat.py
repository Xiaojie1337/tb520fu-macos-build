"""Select the six 26C5035r interfaces required by the retained Apple families.

Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
Upstream-Ref: UniXNU/UniXNU@0c1bac3d51a3009dca1708b15a5198f4b43d057a
"""
import json,subprocess
from lapis_kpi import ROOT,check,sha,spec
from lapis_services import service_spec,SERVICE_ID,SERVICES

COMPAT_ID='8e228007a61b478aff6722b3c33128d2595057f8daf0ad8b3cebe1971e1c6ac4'
SYMBOLS=['_task_get_sanitizer_config','_unrestrict_local_signing_cdhash_with_length',
         '_image4_v2_set_nonce_digest','_image4_v2_roll_nonce',
         '_image4_v2_load_diavlo_root_ca','_image4_v2_load_local_policy']
GUARD='_lapis_check_image4_profile'

def compatibility():
    p=ROOT/'manifests/lapis-compat.lock.json'
    check(sha(p)==COMPAT_ID,'Changed Darwin 26 compatibility lock')
    cfg=json.loads(p.read_bytes())
    reference=service_spec()
    check(cfg['target']=='TB520FU_PRC' and cfg['source']==reference['source']
          and cfg['profile']=='macos-27.3-26C5035r' and cfg['previous']==SERVICE_ID
          and cfg['patches']==spec()['upstream'] and cfg['exports']==SYMBOLS
          and cfg['monitor']=='none' and cfg['monitor_commands_available'] is False
          and cfg['include']==['osfmk/kern/task.c','libkern/image4/image4_v2.c']
          and len(cfg['preserved'])==5 and len(cfg['pre'])==6
          and cfg['pre'].keys()==cfg['upstream'].keys()==cfg['post'].keys()
          and all(h==reference['files'][f][1] for f,h in cfg['pre'].items() if f!='osfmk/kern/task.c')
          and sha(ROOT/cfg['board'])==cfg['board_sha256'],'Unexpected Darwin 26 source selection')
    return cfg

def prepare_compat(up,xnu):
    cfg=compatibility()
    def stage(key):
        for name,h in {**cfg[key],**cfg['preserved']}.items():
            f=xnu/name
            check(f.resolve(strict=True)==f and sha(f)==h,'Inconsistent '+key+' file '+name)
    stage('pre')
    for name,h in {**cfg['patches'],cfg['series']:cfg['series_sha256']}.items():
        check(sha(up/name)==h,'Changed Darwin profile input '+name)
    series=(up/cfg['series']).read_text().splitlines()
    check(series.index('arch:../../../patches/xnu-12377/darwin26-kpi.patch')<
          series.index('../xnu-12377/macos-darwin26-kpi.patch'),'Different Darwin profile order')
    profile=next(n for n in cfg['patches'] if n.startswith('profiles/'))
    for file,include,key in [(up/profile,cfg['include'],'upstream'),(ROOT/cfg['board'],[],'post')]:
        for mode in (['--check'],[],['--reverse','--check']):
            subprocess.run(['git','-C',xnu,'apply',*mode,*['--include='+i for i in include],file],
                           check=True,timeout=30)
        stage(key)
    exports=sum(((xnu/'config'/n).read_text().splitlines()
                  for n in ['Private.exports','Libkern.exports','BSDKernel.exports']),[])
    check(all(exports.count(name)==1 for name in SYMBOLS+SERVICES) and GUARD not in exports,
          'Missing or duplicate 26C5035r interface')
    image4=(xnu/'libkern/image4/image4_v2.c').read_text()
    check(image4.count('lapis_check_image4_profile();')==5 and
          image4.count('return IMAGE4_V2_MONITOR_FAILED;')==4 and
          image4.count('return IMAGE4_V2_INVALID;')==2,
          'Missing runtime profile validation or changed failure contract')
    print('TB520FU: six additional profile interfaces. No Image4 monitor commands available.',flush=True)
    return COMPAT_ID

def verify_symbols(symbols):
    for name in SYMBOLS+[GUARD,'_unrestrict_local_signing_cdhash','_code_signing_configuration']:
        check(symbols.count(name)==1,'Expected one definition of '+name)
