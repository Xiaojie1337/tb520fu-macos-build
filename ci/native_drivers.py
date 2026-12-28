"""Use real XNU compile records for the TB520FU L1 archives. No kernel link or signing."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from stage_drivers import stage, check, sha, once, pin, REF, UP, UFS, BOARD, git
from build_drivers import sources, include_flags
from verify.macho_archive import verify as verify_archive
import public_drivers
import lapis_input
import lapis_display
import lapis_sim_display
import stage_store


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


HOOKS = ROOT/'patches/xnu/core/0001-lapis-boot-drivers.patch'
HOOK_SHA = '21e7a9af97747f4f705653e54ade64338edeb678b497c5e4e26067c782792b59'
HOOK_BASE = {'bsd/kern/bsd_init.c':'2a326866ade7655e132f5e65145a6ac75067afc8525703394a43f49f62473be2',
             'osfmk/console/serial_console.c':'d5a484afab3bfdd1e06fafa3d67c1d15a07afc847f84c010d7b3ff1fa54e8119'}


def apply_hooks(xnu):
    check(sha(HOOKS)==HOOK_SHA and all(sha(xnu/name)==digest for name,digest in HOOK_BASE.items()),
          'Unexpected kernel entry points')
    git(xnu,'apply','--check',HOOKS)
    git(xnu,'apply',HOOKS)
    git(xnu,'apply','--reverse','--check',HOOKS)
    lapis_input.prepare(xnu)
    return {name:sha(xnu/name) for name in HOOK_BASE}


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
    metadata=stage(src,ref,work/'ShengUfs',framework,persistent=True)
    metadata['hooks']=apply_hooks(framework/'.cache/xnu-work')
    (work/'driver-inputs.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print('Pinned TB520FU driver sources:',len(metadata['sources']),'files')


def volatile_driver(up,dest):
    """Keep RamBlock intact in its checkout. Stage the Lapis-only storage adapter."""
    repo=up/'drivers/RamBlock'
    pin(repo,'737f6dae119ef11990e77dc06bcead945098865e')
    source=repo/'NativeRamBlock.cpp'
    check(sha(source)=='772d47a069c50c9bf92f6c9292668340e005a61d996651033d9af2b6474b897c'
          and sha(BOARD/'LapisVolatile.h')=='63c897513f8ef89ab6f1b40ab261ff4d357daf1ce6f6d717305acf5004782feb'
          and sha(BOARD/'LapisSeed.h')=='5c43cd3cec240f934cf57f395618876b800779e3821473c51722ac14dc0cd20c',
          'Review RamBlock and volatile handoff source')
    code=once(source.read_text(),'#include "DirectDisk.h"','#include "DirectDisk.h"\n#include "LapisVolatile.h"\n#include "LapisSeed.h"')
    code=once(code,'  if(packed && range){map->release();return false;}',
              '  const bool plainInput = range != nullptr;\n  if(packed && range){map->release();return false;}')
    code=once(code,'  // Boot memory belongs to the loader/kernel;',
              '  if (!lapisValidSeedWindow(packedInput, plainInput, physical, bytes)) return false;\n'
              '  // Boot memory belongs to the loader/kernel;')
    code=once(code,'  uint64_t logical=bytes;', '''
  // No persistent fallback, only the packed seed explicitly marked ephemeral.
  if (!packedInput || !&native_ufs_store_mode || native_ufs_store_mode()) return false;
  IORegistryEntry *chosen=IORegistryEntry::fromPath("/chosen",gIODTPlane);
  if (!chosen) return false;
  OSData *property=OSDynamicCast(OSData, chosen->getProperty("ephemeral-storage"));
  uint32_t ephemeral=0;
  if (property && property->getLength()==sizeof(ephemeral))
      memcpy(&ephemeral,property->getBytesNoCopy(),sizeof(ephemeral));
  chosen->release();
  if (ephemeral!=1) return false;
  uint64_t logical=bytes;''')
    code=once(code,'    if(logical>0x80000000ULL){',
              '    if(logical!=kLapisLogical)return false;\n    if(logical>0x80000000ULL){')
    # Ensure the upstream destructor owns even a partially imported seed.
    code=once(code,'      big.bytes=logical;big.capacity=nonzero;',
              '      isBig=true;big.bytes=logical;big.capacity=nonzero;')
    code=once(code,'    memory=nullptr;\n  }else{','''
    if (!lapisValidSeed(logical,seedHash)) return false;
    struct Tables {
      uint8_t **allocateZeroedTable(uint64_t count) {
        return static_cast<uint8_t **>(IOMallocZero(count*sizeof(uint8_t *)));
      }
      void releaseTables(uint64_t *index,uint8_t **page,uint64_t count) {
        IOFree(index,count*sizeof(uint64_t));
        IOFree(page,count*sizeof(uint8_t *));
      }
    } tables;
    if (!lapisTakeVolatile(big,sparse,ephemeral,native_ufs_store_mode(),tables)) return false;
    isBig=false;
    memory=nullptr;
  }else{''')
    code=once(code,'    unsigned mode = &native_ufs_store_mode ? native_ufs_store_mode() : 0;',
              '''    unsigned mode = &native_ufs_store_mode ? native_ufs_store_mode() : 0;
    if (mode) { online=false; IOLockUnlock(gate); return; }''')
    staged=dest/source.name
    staged.write_text(code)
    return staged


def build(work, *, sim_display=False):
    up=work/'UniXNU'
    os.environ.update(UNIXNU_XNU_ARCH='arm64e',UNIXNU_IOS_VERSION='27.0',UNIXNU_XNU_TARGET='macosx',
                      ZERO_AR_DATE='1')
    src=work/'lapis-sources'
    meta=json.loads((work/'driver-inputs.json').read_bytes())
    check(meta['tb710fu']==REF and meta['framework']==UP and meta['shengufs']==UFS and
          set(meta['hooks'])==set(HOOK_BASE) and sha(HOOKS)==HOOK_SHA and
          all(sha(up/'.cache/xnu-work'/p)==h for p,h in meta['hooks'].items()) and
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
                source_commit=os.environ.get('GITHUB_SHA'),hook_patch_sha256=HOOK_SHA,
                hook_imports={},definitions={},kernel_make_succeeded=status['make_exit']==0,
                flashable=False,device_verified=False)
    summary=work/'native-drivers.json'
    def save():
        summary.write_text(json.dumps(report,indent=2)+'\n')
    save()
    for name,expected in [('bsd/DEVELOPMENT/bsd_init.o',
                            {'_native_tb520fu_gop_display_start','_tb710fu_cdc_start','_native_source_storage_start',lapis_input.START}),
                           ('osfmk/DEVELOPMENT/serial_console.o',{'_tb710fu_cdc_log_tap_putc'})]:
        path=obj/name
        matches=[path] if path.exists() else list(obj.rglob(path.name))
        if len(matches)==1:
            target.check_object(matches[0].read_bytes(),path.name)
            emitted=set(subprocess.check_output(['xcrun','nm','-u','-j',matches[0]],text=True).splitlines())
            report['hook_imports'][path.name]=sorted(emitted&expected)
        if report['hook_imports'].get(path.name)!=sorted(expected):
            print('FAILED: hook references missing in',path.name)
            report['failed'].append(path.name)
        save()
    io=up/'refer/IOStorageFamily'
    vroot=up/'kits/VerifiedRoot'
    virtio=up/'drivers/VirtioMmioBlock'
    configured=headers.prepare(io,storage.STORAGE_PIN,dest/'headers')
    # Follow UniXNU/scripts/build-sheng-source-drivers.py. Public IOHIDFamily
    # headers first, generated HIDDriverKit headers from the macOS SDK last.
    hid=up/'refer/IOHIDFamily'
    headers.pinned_source(hid,'e31e90a24c27ad6cbe981650d12a1a4124065b03')
    hid_root=dest/'input-headers'
    for srcdir,relative in ((hid/'IOHIDFamily','IOKit/hid'),
                            (hid/'IOHIDSystem/IOKit/hidsystem','IOKit/hidsystem')):
        to=hid_root/relative
        to.mkdir(parents=True)
        for f in sorted(srcdir.glob('*.h')):
            shutil.copyfile(f,to/f.name)
    sdk=Path(configured['sdk'])/'System/Library/Frameworks/Kernel.framework/Versions/A/Headers'
    check((hid_root/'IOKit/hid/IOHIDDevice.h').is_file() and (sdk/'HIDDriverKit/IOHIDDevice.h').is_file(),
          'Missing generated HIDDriverKit interface')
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
    ram=stage_store.persistent_driver(up,dest,package/'SourceRootBinding.cpp')
    report['persistent']=stage_store.evidence(ram,src/'ufs/NativeUfs.cpp')
    storage_inc.append(up/'drivers/RamBlock')
    if sim_display == 'v2':
        import lapis_sim_display_v2 as display_tools
    else:
        display_tools=lapis_sim_display if sim_display else lapis_display
    if sim_display:
        display_builder,display_abi=display_tools.stage(src/'gop',dest,ref=work/'ref',existing=True)
    else:
        display_builder,display_abi=display_tools.stage(work/'ref',src/'gop',dest)
    framebuffer=dest/lapis_display.OBJECTS[0]
    groups={
        'LapisBoard':sources(src),
        'LapisGOP':[BOARD/'LapisConsole.cpp',*(dest/n for n in lapis_display.OBJECTS)],
        'LapisPresenter':[src/'gop/NativeGOPPresenter.cpp'],
        'LapisCDC':[package/'Tb710fuUsbCdc/CdcXnu.c',package/'Tb710fuRpmhXnu.cpp'],
        'LapisEPSS':[package/'Tb710fuCpuFreq.cpp'],
        'LapisInput':[BOARD/'LapisInput.cpp',BOARD/'LapisHid.cpp'],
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
            if family=='LapisGOP':
                includes=includes+[src/'gop',up/'.cache/xnu-work/libkern']
                opts+=['-DNATIVE_LEGACY_MACOS=1']
            if family=='LapisInput':
                opts+=['-I'+str(hid_root),'-idirafter',str(sdk)]
            cmd=adapter.compile_command(recipe,path,out,includes,opts)
            cmd=['--target='+target.TRIPLE if v.startswith('--target=') else v for v in cmd]
            if out.name in public_drivers.NAMES:
                cmd+=['-g0','-fno-record-command-line',
                      '-ffile-prefix-map='+str(work)+'=build',
                      '-ffile-prefix-map='+str(ROOT)+'=tb520fu']
            # The unmodified Apple IOStorageFamily file follows the upstream recipe.
            # Keep the complete warning stream locally on the runner.
            if path==base:
                cmd.append('-Wno-error')
            if path.name=='LapisHid.cpp':
                cmd+=['-Xclang','-fdump-record-layouts']
            try:
                result=subprocess.run(cmd,cwd=recipe['directory'],text=True,timeout=100,
                                      stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
                (dest/(path.stem+'.log')).write_text(result.stdout)
                if result.returncode:
                    errors=[s for s in result.stdout.splitlines() if 'error:' in s or 'warning:' in s]
                    for line in (errors or result.stdout.splitlines())[:12]:
                        print(path.name,re.sub(r'/(?:Users|private|home|Applications)/[^\s:]+/','<build>/',line)[:240])
                    raise RuntimeError('Compiler returned '+str(result.returncode))
                target.check_object(out.read_bytes(),path.name)
                if path.name=='LapisHid.cpp':
                    layout=re.search(r'^\s*0 \| class IOHIDDevice\s*\n(?:(?!\*\*\* Dumping).)*?'
                                     r'\[sizeof=(\d+),',result.stdout,re.M|re.S)
                    check(layout,'IOHIDDevice size missing in Apple Clang output')
                    size=int(layout[1])
                    report['hid_interface']=dict(source_instance_bytes=size,reference_instance_bytes=0xd0,
                        size_matches_reference=size==0xd0,dispatch_abi_verified=False,
                        local_firmware_required=True,enabled_in_boot=False,transport='NGPUADD2')
                    print('IOHIDDevice source bytes',size,'reference',0xd0,'ABI qualification pending')
                if path in (base,src/'ufs/NativeUfs.cpp',ram,BOARD/'LapisHid.cpp',framebuffer):
                    init='__GLOBAL__sub_I_'+path.name
                    late=out.with_suffix('.late.o')
                    storage.defer_constructor(out,late,init)
                    target.check_object(late.read_bytes(),path.name+' late')
                    storage.require_no_eager_constructors(late.read_bytes(),path.name)
                    external=subprocess.check_output(['xcrun','nm','-g','-j','-U',late],text=True)
                    check(init in external.splitlines(),'Missing late constructor')
                    out=late
                    if path==framebuffer:
                        display=display_tools.audit(display_builder,display_abi,late,dest)
                        display_tools.verify_receipt(display)
                        report['display_abi']=display
                        print('Verified',display['slots'],'GOP slots,',len(display['owned']),
                              'family methods and',len(display['base']),'base methods',flush=True)
                members.append(out)
                report['objects'][path.name]=sha(out)
            except (RuntimeError, ValueError, SystemExit, subprocess.SubprocessError) as exc:
                report['failed'].append(path.name)
                print('FAILED',path.name,type(exc).__name__,str(exc)[:130] if isinstance(exc,ValueError) else '',flush=True)
                if path==framebuffer:
                    save()
                    raise
            save()
        if len(members)==len(files):
            if family=='LapisInput':
                adapters=lapis_input.build(dest,members,target)
                report['input_abi']=dict(manifest=lapis_input.IDENTITY,hook=lapis_input.HOOK_ID,
                                         parser=lapis_input.PARSER,adapters={p.name:sha(p) for p in adapters})
                members.extend(adapters)
            archive=dest/('lib'+family+'.a')
            try:
                subprocess.run(['xcrun','libtool','-static','-o',archive,*members],check=True,timeout=60)
                verified=verify_archive(archive,members)
                if family=='LapisStorage':
                    undefined=subprocess.check_output(['xcrun','nm','-u','-j',archive],text=True)
                    check('_boot_progress_poll' not in undefined.splitlines(),'Unwanted observer import')
                defined=set(subprocess.check_output(['xcrun','nm','-g','-j','-U',archive],text=True).splitlines())
                if family=='LapisStorage':
                    check(stage_store.SYMBOLS<=defined,'Missing native storage and GPT APIs')
                if family=='LapisGOP':
                    undefined=set(subprocess.check_output(['xcrun','nm','-u','-j',archive],text=True).splitlines())
                    lapis_display.check_archive(defined,undefined)
                if family=='LapisInput':
                    missing=set(subprocess.check_output(['xcrun','nm','-u','-j',members[0]],text=True).splitlines())
                    deps={'_lapis_hid_power','_lapis_hid_publish','_lapis_hid_report','_lapis_hid_source_size',
                          '_lapis_hid_stop','__GLOBAL__sub_I_LapisHid.cpp'}
                    check(deps<=missing and deps<=defined and '_native_tb520fu_input_start' in defined,
                          'Missing HID exports or input entry')
                    report['input_abi']['bus']=lapis_input.check_transport(members[0])
                imports=set().union(*report['hook_imports'].values())
                for sym in sorted(defined & imports):
                    check(sym not in report['definitions'],'Duplicate provider for '+sym)
                    report['definitions'][sym]=family
                report['archives'][family]=verified
                print('PASS',family,len(members),'Mach-O objects',flush=True)
            except (ValueError,subprocess.SubprocessError) as exc:
                print('FAILED',family,type(exc).__name__,str(exc)[:120] if isinstance(exc,ValueError) else '',flush=True)
                report['failed'].append(family)
            save()
    expected={'_native_tb520fu_gop_display_start':'LapisGOP','_tb710fu_cdc_start':'LapisCDC',
              '_native_source_storage_start':'LapisStorage','_tb710fu_cdc_log_tap_putc':'LapisBoard',
              lapis_input.START:'LapisInput'}
    report['driver_entry_points_resolved']=report['definitions']==expected
    report['first_boot_archives']=lapis_input.ARCHIVES
    report['auxiliary_archives']=['LapisEPSS','LapisPresenter']
    save()
    print('TB520FU native driver audit',len(report['objects']),'objects. Unlinked. Failed:',report['failed'])
    check(not report['failed'] and len(report['archives'])==len(groups)
          and report['driver_entry_points_resolved'],'Incomplete native driver set')
    public_drivers.export(work,report)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work',type=Path,required=True)
    ap.add_argument('--prepare',action='store_true')
    displays=ap.add_mutually_exclusive_group()
    displays.add_argument('--sim-display',action='store_true')
    displays.add_argument('--sim-display-v2',action='store_true')
    args=ap.parse_args()
    work=args.work.resolve(strict=True)
    if args.prepare:
        prepare(work)
    else:
        build(work,sim_display='v2' if args.sim_display_v2 else args.sim_display)
