"""Use real XNU compile records for the TB520FU L1 archives. No kernel link or signing."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from stage_drivers import stage, check, sha, once, pin, REF, UP, UFS, BOARD, git
from build_drivers import sources, include_flags


def module(p):
    spec=importlib.util.spec_from_file_location(p.stem,p)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def checkout(folder,repo,commit):
    if not folder.exists():
        folder.mkdir()
        git(folder,'init','-q')
        git(folder,'remote','add','origin','https://github.com/'+repo+'.git')
        git(folder,'fetch','-q','--depth=1','--filter=blob:none','origin',commit)
        if commit==REF:
            git(folder,'sparse-checkout','set','--no-cone','/package/','/scripts/','/patches/ufs/',
                '/upstream.lock.json')
        git(folder,'checkout','-q','--detach','FETCH_HEAD')
    pin(folder,commit)


def prepare(work):
    framework=work/'UniXNU'
    report=json.loads((work/'native-inputs.json').read_bytes())
    check(report['sources']['UniXNU/UniXNU']==UP and
          report['baseline']==sha(ROOT/'manifests/baseline.lock.json'), 'Wrong XNU baseline')
    for path in ('drivers/RamBlock','drivers/VirtioMmioBlock','kits/VerifiedRoot',
                 'drivers/ArmCpu','drivers/ArmDTPlatform','drivers/QcomGeniSpi','drivers/GopFramebuffer'):
        pin(framework/path,report['sources'][path])
    ref=work/'ref'
    checkout(ref,'limingerf/UniXNU-tb710fu',REF)
    checkout(work/'ShengUfs','UniXNU/ShengUfs',UFS)
    src=work/'lapis-sources'
    metadata=stage(src,ref,work/'ShengUfs',framework)
    (work/'driver-inputs.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print('Pinned TB520FU driver sources:',len(metadata['sources']),'files')


def build(work):
    up=work/'UniXNU'
    os.environ.update(UNIXNU_XNU_ARCH='arm64e',UNIXNU_IOS_VERSION='27.0',UNIXNU_XNU_TARGET='macosx',
                      ZERO_AR_DATE='1')
    src=work/'lapis-sources'
    meta=json.loads((work/'driver-inputs.json').read_bytes())
    check(meta['tb710fu']==REF and meta['framework']==UP and meta['shengufs']==UFS and
          all(sha(src/p)==h for p,h in meta['sources'].items()), 'Staged driver inputs changed')
    dest=work/'native-lapis'
    dest.mkdir()
    package=src/'package'
    target=module(up/'scripts/kernel_target.py')
    storage=module(src/'scripts/build-tb710fu-source-storage.py')
    adapter=module(src/'scripts/build-tb710fu-ufs-adapter.py')
    headers=module(up/'scripts/prepare-storage-headers.py')
    check(target.TRIPLE=='arm64e-apple-ios27.0' and storage.LOCK['unixnu']['commit']==UP,'Wrong target')
    obj=up/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    records={}
    for kind,name in [('cpp','iokit/DEVELOPMENT/IOPlatformExpert.cpo'),('c','osfmk/DEVELOPMENT/startup.o')]:
        target.check_object((obj/name).read_bytes(),name)
        records[kind]=json.loads((obj/(name+'.json')).read_text().strip().rstrip(','))
    status=json.loads((work/'kernel-objects.json').read_bytes())
    report=dict(target='TB520FU_PRC',stage='native-drivers',abi=target.TRIPLE,
                bootstrap_make_exit=status['make_exit'],bootstrap_objects=status['objects'],
                objects={},archives={},failed=[],kernel_linked=False,prelinked=False,
                flashable=False,device_verified=False)
    summary=work/'native-drivers.json'
    def save():
        summary.write_text(json.dumps(report,indent=2)+'\n')
    save()
    io=up/'refer/IOStorageFamily'
    vroot=up/'kits/VerifiedRoot'
    virtio=up/'drivers/VirtioMmioBlock'
    headers.prepare(io,storage.STORAGE_PIN,dest/'headers')
    anchor,policies=storage.policy_bundle(up,dest)
    report['policy_bundle_sha256']=policies['bundle_sha256']
    base=dest/'IOBlockStorageDevice.cpp'
    marker='OSDefineMetaClassAndAbstractStructors(IOBlockStorageDevice,IOService)'
    base.write_text(once((io/base.name).read_text(),marker,'''
extern "C" const OSMetaClass *native_source_storage_parent(void);
OSDefineMetaClassWithInit(IOBlockStorageDevice, IOService, )
IOBlockStorageDevice::MetaClass::MetaClass()
    : OSMetaClass("UniXNUBlockStorageDevice", native_source_storage_parent(), sizeof(IOBlockStorageDevice)) {}
OSDefineAbstractStructors(IOBlockStorageDevice, IOService)
OSDefineOperatorMethods(IOBlockStorageDevice)
'''))
    osx=dest/'macos-target.h'
    osx.write_text('#include <TargetConditionals.h>\n#undef TARGET_OS_OSX\n#define TARGET_OS_OSX 1\n')
    common=[dest,dest/'headers/include',up/'.cache/xnu-work/osfmk']
    storage_inc=[vroot/'include',virtio]
    flags=['-include',str(osx)]
    storage_flags=['-DNATIVE_UFS_SOURCE_API=1','-DNATIVE_VERIFIED_BLOCK=1',
                   '-DNATIVE_VERIFIED_BLOCK_MULTI_POLICY=1','-DNATIVE_VERIFIED_POLICY_HANDOFF=1',
                   '-DTB710FU_UFS_NO_BOOT_OBSERVER=1']
    ram=up/'drivers/RamBlock/NativeRamBlock.cpp'
    groups={
        'LapisBoard':sources(src),
        'LapisGOP':[src/'gop/NativeGOPPresenter.cpp'],
        'LapisCDC':[package/'Tb710fuUsbCdc/CdcXnu.c',package/'Tb710fuRpmhXnu.cpp'],
        'LapisEPSS':[package/'Tb710fuCpuFreq.cpp'],
        'LapisStorage':[base,src/'ufs/NativeUfs.cpp',ram,package/'SourceStorage.cpp',
            package/'SourceRootPolicies.cpp',package/'SourceRootBinding.cpp',
            vroot/'src/verified_root.c',vroot/'adapters/xnu_crypto.c',anchor]}
    for family,files in groups.items():
        members=[]
        for path in files:
            recipe=records['c' if path.suffix=='.c' else 'cpp']
            out=dest/(path.stem+'.o')
            includes=common+(storage_inc if family=='LapisStorage' else [])
            opts=flags+include_flags(src)+(storage_flags if family=='LapisStorage' else [])
            cmd=adapter.compile_command(recipe,path,out,includes,opts)
            cmd=['--target='+target.TRIPLE if v.startswith('--target=') else v for v in cmd]
            # The unmodified Apple IOStorageFamily file follows the upstream recipe.
            # Keep the complete warning stream locally on the runner.
            if path==base:
                cmd.append('-Wno-error')
            try:
                result=subprocess.run(cmd,cwd=recipe['directory'],text=True,timeout=100,
                                      stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
                (dest/(path.stem+'.log')).write_text(result.stdout)
                if result.returncode:
                    errors=[s for s in result.stdout.splitlines() if 'error:' in s or 'warning:' in s]
                    for line in (errors or result.stdout.splitlines())[:6]:
                        print(path.name,re.sub(r'/(?:Users|private|home|Applications)/[^\s:]+/','<build>/',line)[:240])
                    raise RuntimeError('Compiler returned '+str(result.returncode))
                target.check_object(out.read_bytes(),path.name)
                if path in (base,src/'ufs/NativeUfs.cpp',ram):
                    init='__GLOBAL__sub_I_'+path.name
                    late=out.with_suffix('.late.o')
                    storage.defer_constructor(out,late,init)
                    target.check_object(late.read_bytes(),path.name+' late')
                    storage.require_no_eager_constructors(late.read_bytes(),path.name)
                    external=subprocess.check_output(['xcrun','nm','-g','-j','-U',late],text=True)
                    check(init in external.splitlines(),'Missing late constructor')
                    out=late
                members.append(out)
                report['objects'][path.name]=sha(out)
            except (RuntimeError, ValueError, SystemExit, subprocess.SubprocessError) as exc:
                report['failed'].append(path.name)
                print('FAILED',path.name,type(exc).__name__,flush=True)
            save()
        if len(members)==len(files):
            archive=dest/('lib'+family+'.a')
            subprocess.run(['xcrun','ar','rcs',archive,*members],check=True)
            check(subprocess.check_output(['xcrun','ar','t',archive],text=True).splitlines()==
                  [p.name for p in members],'Archive member mismatch')
            if family=='LapisStorage':
                undefined=subprocess.check_output(['xcrun','nm','-u','-j',archive],text=True)
                check('_boot_progress_poll' not in undefined.splitlines(),'Unwanted observer import')
            report['archives'][family]=dict(sha256=sha(archive),size=archive.stat().st_size,members=len(members))
            print('PASS',family,len(members),'Mach-O objects',flush=True)
            save()
    print('TB520FU native driver audit',len(report['objects']),'objects. Unlinked. Failed:',report['failed'])
    check(not report['failed'] and len(report['archives'])==len(groups),'Incomplete native driver set')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work',type=Path,required=True)
    ap.add_argument('--prepare',action='store_true')
    args=ap.parse_args()
    (prepare if args.prepare else build)(args.work.resolve(strict=True))
