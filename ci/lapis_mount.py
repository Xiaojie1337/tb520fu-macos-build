"""One macOS VFS composition for the owner's pinned TB520FU volume set."""
import json,shutil,subprocess
from lapis_kpi import ROOT,check,sha
from lapis_driverkit import IDENTITY as KIT,kit_spec

MOUNT_ID='cfc193d68f2d8fc81d04aaf9b487439f2055fdd4866c37dcc0ab4bcdb79d2312'
BOARD=ROOT/'board/tb520fu/drivers'

def volumes():
    lock=ROOT/'manifests/lapis-volumes.lock.json'
    check(sha(lock)==MOUNT_ID,'Volume pin set changed')
    cfg=json.loads(lock.read_bytes())
    check(cfg['source']==kit_spec()['source'] and cfg['target']=='TB520FU_PRC' and
          cfg['previous']==KIT and len(cfg['pre'])==4 and len(cfg['steps'])==5 and
          cfg['post'].keys()==cfg['pre'].keys()==cfg['upstream'].keys() and
          set(cfg['headers'])=={'LapisMount.h','LapisVolumePins.h'} and
          all(sha(BOARD/n)==v for n,v in cfg['headers'].items()) and
          sha(ROOT/cfg['board'])==cfg['board_sha256'],'Unexpected startup sources')
    return cfg

def prepare_mount(up,xnu):
    cfg=volumes()
    def stage(key):
        for name,digest in cfg[key].items():
            check(not (xnu/name).is_symlink() and sha(xnu/name)==digest,'VFS '+key+' '+name)
    def apply(src,only=None):
        for mode in (['--check'],[],['--reverse','--check']):
            subprocess.run(['git','-C',xnu,'apply',*mode,*(['--include='+only] if only else []),src],
                           check=True,timeout=30)
    stage('pre')
    for n,value in cfg['references'].items():
        check(sha(up/n)==value,'Wrong macOS profile '+n)
    for item in cfg['steps']:
        src=up/item['path']
        check(sha(src)==item['sha256'],'Unexpected VFS source')
        apply(src,item['only'])
        check(sha(xnu/item['only'])==item['output'],'Upstream VFS stage changed')
    stage('upstream')
    apply(ROOT/cfg['board'])
    stage('post')
    for name,digest in cfg['headers'].items():
        dst=xnu/'bsd/kern'/name
        check(not dst.exists() and not dst.is_symlink(),'Unexpected mount header')
        shutil.copyfile(BOARD/name,dst)
        check(sha(dst)==digest,'Staged mount header changed')
    text=(xnu/'bsd/kern/kern_exec.c').read_text()
    marker='error = lapis_prepare_volumes(p, (user_addr_t)scratch_addr);'
    check(text.count(marker)==1 and text.index('load_init_program(proc_t p)')<text.index(marker)<
          text.index('memorystatus_init_at_boot_snapshot();') and
          'native_union_readdir_report' not in (xnu/'bsd/vfs/vfs_syscalls.c').read_text(),
          'Mount stage moved or duplicated')
    print('TB520FU: verified APFS startup, firmlinks and directory continuation',flush=True)
    return MOUNT_ID

def inspect_kernel(path):
    cfg=volumes()['binding']
    from lapis_mount_binary import scan
    data=path.read_bytes()
    scan(data,cfg,guarded=True)
    check(all((name+'\0').encode() in data for name in cfg['uuids']) and
          b'Lapis APFS: launch prerequisites failed, errno %d' in data and
          b'com.apple.private.bindfs-allow\0' in data and b'AMFI registration\0' in data and
          b'bindfs authorization\0' in data and
          b'_lapis_prepare_volumes\0' in data and b'_lapis_resolve\0' in data and
          b'_lapis_mount_apfs\0' in data and b'_lapis_link_data\0' in data and
          b'/System/Volumes/Preboot/Cryptexes/App\0' in data,'Missing startup operations')
