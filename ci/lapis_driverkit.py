"""Use the pinned DriverKit declaration and a local, typed TB520FU console service."""
from pathlib import Path
import json,subprocess
from lapis_kpi import ROOT,sha,check,spec
from lapis_services import SERVICE_ID,service_spec

IDENTITY='9e038419c0937b233ffddc89659e221f476fa1a4f29e1f11bf58849b0c1d5d49'
PROVIDER='e8662b2a32fd0090a5e4dad7b1645423e80594d741e4a196380123a6c0d802be'
ENTRY='__ZN9IOService20CallPlatformFunctionEP8OSStringbP12OSDictionaryPS3_PFiP15OSMetaClassBase5IORPCE'
HANDLER='_native_tb520fu_platform_call'

def kit_spec():
    lock=ROOT/'manifests/lapis-driverkit.lock.json'
    check(sha(lock)==IDENTITY,'Wrong DriverKit lock')
    info=json.loads(lock.read_bytes())
    check(info['target']=='TB520FU_PRC' and info['previous']==SERVICE_ID and
          info['source']==service_spec()['source'] and len(info['pre'])==3 and
          info['pre'].keys()==info['upstream'].keys()==info['post'].keys() and
          sha(ROOT/info['board'])==info['board_sha256'] and
          sha(ROOT/'board/tb520fu/drivers/LapisConsole.cpp')==PROVIDER,
          'Unexpected local DriverKit provider')
    return info

def prepare_kit(up,xnu):
    info=kit_spec()
    def check_stage(name):
        for rel,value in info[name].items():
            check(not (xnu/rel).is_symlink() and sha(xnu/rel)==value,'Mismatched DriverKit input '+rel)
    check_stage('pre')
    patch=info['profile_patch']
    check(sha(up/patch)==spec()['upstream'][patch],'Unexpected Darwin 26 interface source')
    for path,phase in [(up/patch,'upstream'),(ROOT/info['board'],'post')]:
        for flags in (['--check'],[],['--reverse','--check']):
            subprocess.run(['git','-C',xnu,'apply',*flags,*['--include='+n for n in info['pre']],path],
                           check=True,timeout=30)
        check_stage(phase)
    print('TB520FU: verified DriverKit declaration and local dispatch',flush=True)
    return IDENTITY
