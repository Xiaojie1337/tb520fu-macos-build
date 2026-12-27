"""Build and replay TB520FU Lapis drivers without accessing hardware or signing any image."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from stage_drivers import ROOT, BOARD, stage, once, sha, check, UP, pin
from verify.platform_check import verify_adt

WARN=['-Wall','-Wextra','-Werror','-Wno-unused-parameter']
HOST=['-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-no-pie']
CDC=['CdcAcmProtocol','CdcDwc3','CdcKernelTap','CdcLogRing','CdcTransportGuard']


def sources(src):
    pkg=src/'package'
    return [src/'geni/GeniSpi.c',pkg/'Tb710fuInput/Tb710fuNvt.c',pkg/'Tb710fuInput/Tb710fuHid.c',
            pkg/'Tb710fuAudio/Tb710fuAcf.c',pkg/'Tb710fuPower/Tb710fuBattmgr.c',
            BOARD/'LapisBoard.c',BOARD/'LapisCpu.cpp',BOARD/'LapisTouch.c',
            *(pkg/'Tb710fuUsbCdc'/(name+'.c') for name in CDC)]


def include_flags(src):
    pkg=src/'package'
    return ['-I'+str(p) for p in [BOARD,pkg,pkg/'Tb710fuInput',pkg/'Tb710fuUsbCdc',
                                   pkg/'Tb710fuAudio',src/'geni',src]]


def run(args, cwd, timeout=100):
    process = subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                             text=True,timeout=timeout)
    if process.returncode:
        print(process.stdout[-3800:],file=sys.stderr)
        raise RuntimeError(f'{Path(args[0]).name} failed: {process.returncode}')
    return process.stdout.strip()


def replay(src, peripheral):
    # Use the real upstream GENI FIFO model. Only attach a deterministic NT36532E
    # slave to it, and run the unmodified upstream test separately.
    model=(src/'geni/Test/geni-spi.c').read_text()
    part=model[:model.index('static struct { unsigned clean')]
    part=once(part,'#include "../GeniSpi.h"', '#include "GeniSpi.h"')
    part=once(part,'static uint8_t slave(uint8_t in, size_t i) { return (uint8_t)((in ^ 0x5a) + (uint8_t)i); }',
              '#define slave lapis_slave')
    part=once(part,'        m->irq |= GENI_M_CMD_DONE;',
              '        lapis_transaction(m->seen_tx,m->seen_n,m->rx_ops);\n        m->irq |= GENI_M_CMD_DONE;')
    (src/'lapis_geni_model.h').write_text(part)
    flags=HOST+WARN+include_flags(src)
    tests={}
    def test(name,cmd,*args):
        run(cmd+['-o',src/name],src)
        received=run([src/name,*args],src)
        tests[name]=dict(passed=True,lines=received.splitlines())
        print(name,received[:650] or 'PASS',flush=True)

    run(['g++','-std=c++17',*flags,'-c',BOARD/'LapisCpu.cpp','-o','cpu-host.o'],src)
    c=[p for p in sources(src) if p.suffix=='.c' and p.stem not in CDC+['Tb710fuBattmgr']]
    test('lapis-devices',['gcc','-std=gnu11',*flags,ROOT/'tests/lapis_devices.c',ROOT/'tests/lapis_spi.c',
                          *c,'cpu-host.o'],peripheral/'aw882xx_acf.bin',peripheral/'novatek_ts_tianma_fw.bin')
    test('geni-spi',['gcc','-std=gnu11',*flags,src/'geni/Test/geni-spi.c',src/'geni/GeniSpi.c'])
    test('lapis-pins',['gcc','-std=gnu11',*flags,ROOT/'tests/lapis_pins.c'])
    test('lapis-bus',['gcc','-std=gnu11',*flags,ROOT/'tests/lapis_bus.c'])
    test('lapis-power',['g++','-std=c++17',*flags,'-I',src/'ufs',ROOT/'tests/lapis_power.cpp'])
    check(tests['lapis-power']['lines']==[
        'PASS UFS qualification: 211 valid, 111 refused, no HCI reads when power fails'],
        'Incomplete UFS power and queue checks')
    for f in ('SmmuTakeover','RootCommands','RootLayout'):
        test(f,['g++','-std=c++17',*flags,'-Wno-unused-function','-Wno-unused-variable',
                src/('ufs/tests/'+f+'.cpp'),'-lcrypto'])
    d=src/'package/Tb710fuUsbCdc'
    for f in ('dwc3','hardware','kernel_tap'):
        test('cdc-'+f,['gcc','-std=gnu11',*flags,d/('Test/cdc_'+f+'_test.c'),*(d/(n+'.c') for n in CDC)])
    return tests


def build(src,framework,out):
    toolchain=Path(os.environ['UNIXNU_TOOLCHAIN'])
    cc=toolchain/'llvm/bin/clang'
    sdk=framework/'.cache/fakeroot'
    k=sdk/'System/Library/Frameworks/Kernel.framework'
    check((sdk/'.xnu-12377.121.6-headers').is_file() and (k/'PrivateHeaders/string.h').is_file(),
          'Build XNU headers before compiling Lapis')
    pin(framework/'.cache/xnu-work','ac9718fb1af618d5ce8678d0dc6e8a58f252216f')
    os.environ.update(UNIXNU_XNU_ARCH='arm64e',UNIXNU_IOS_VERSION='27.0',UNIXNU_XNU_TARGET='macosx',
                      ZERO_AR_DATE='1')
    spec=importlib.util.spec_from_file_location('target',framework/'scripts/kernel_target.py')
    target=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(target)
    check(target.TRIPLE=='arm64e-apple-ios27.0','Unexpected driver ABI')
    flags=['-target',target.TRIPLE,'-mkernel','-ffreestanding','-mgeneral-regs-only','-O2','-DKERNEL=1',
           '-DXNU_TARGET_OS_OSX','-fptrauth-function-pointer-type-discrimination',
           '-isysroot',sdk,'-isystem',k/'PrivateHeaders','-isystem',k/'Headers',*WARN,*include_flags(src)]
    objects=[]
    for f in sources(src):
        obj=out/(f.stem+'.o')
        lang=['-std=gnu11'] if f.suffix=='.c' else ['-std=c++17','-fno-exceptions','-fno-rtti']
        run([cc,*flags,*lang,'-c',f,'-o',obj],src)
        target.check_object(obj.read_bytes(),obj.name)
        objects.append(obj)
    archive=out/'libLapisDrivers.a'
    run(['llvm-ar','--format=darwin','rcsD',archive,*objects],src)
    check(run(['llvm-ar','t',archive],src).splitlines()==[o.name for o in objects],'Archive member list changed')
    for obj in objects:
        data=subprocess.check_output(['llvm-ar','p',archive,obj.name],timeout=15)
        check(data==obj.read_bytes(),'Wrong object in library')
    return dict(abi=target.TRIPLE,compiler=run([cc,'--version'],src).splitlines()[0],
                objects={o.name:sha(o) for o in objects},archive=archive.name,archive_sha256=sha(archive),
                archive_bytes=archive.stat().st_size)


def inputs(adt,fw):
    j=json.loads((adt/'build-receipt.json').read_bytes())
    check(j['stage']=='offline-adt' and j['target']=='TB520FU_PRC' and j['unixnu']==UP
          and j['baseline_sha256']==sha(ROOT/'manifests/baseline.lock.json')
          and j['hardware_sha256']==sha(adt/'tb520fu-hardware.dtb') and
          j['adt_sha256']==sha(adt/'tb520fu-candidate.adt'), 'Wrong Lapis ADT')
    verify_adt((adt/'tb520fu-candidate.adt').read_bytes(),volume_uuid=j['root_volume_uuid'])
    file=ROOT/'manifests/lapis-firmware.lock.json'
    lock=json.loads(file.read_bytes())
    record=json.loads((fw/'build-receipt.json').read_bytes())
    check(record['source_lock']==sha(file) and record['target']==j['target'] and
          record['factory']==j['firmware']==lock['release'],'Firmware selection changed')
    for name in ('aw882xx_acf.bin','novatek_ts_tianma_fw.bin'):
        check(lock['vendor'][name]==record['files'][name]['sha256']==sha(fw/name), 'Changed peripheral '+name)
    return j['adt_sha256'],sha(file)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('adt','firmware','work','reference','ufs','output'):
        ap.add_argument('--'+name,type=Path,required=True)
    ap.add_argument('--reference-files',type=Path)
    args=ap.parse_args()
    check(sys.platform=='linux' and not sys.flags.optimize,'Linux, assertions enabled required')
    out=args.output.resolve()
    check(out.is_relative_to((ROOT/'build').resolve()) and out!=(ROOT/'build').resolve(),'Use build subdirectory')
    adt,fw=inputs(args.adt,args.firmware)
    work=args.work.resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=work,prefix='lapis-build-') as tmp:
        src=Path(tmp)/'src'
        dest=Path(tmp)/'objects'
        dest.mkdir()
        base=stage(src,args.reference,args.ufs,work/'UniXNU',args.reference_files)
        tests=replay(src,args.firmware.resolve())
        result=build(src,work/'UniXNU',dest)
        report=dict(target='TB520FU_PRC',stage='freestanding-drivers',adt_sha256=adt,
                    firmware_lock_sha256=fw,origins=base,tests=tests,**result,
                    board_sources={p.name:sha(p) for p in sorted(BOARD.iterdir()) if p.is_file()},
                    test_sources={p.name:sha(p) for p in sorted((ROOT/'tests').glob('lapis*.c'))+
                                  [ROOT/'tests/lapis_power.cpp']},
                    recipe_sha256=sha(Path(__file__)),ufs_host_only=True,cdc_platform_linked=False,
                    xnu_linked=False,prelinked=False,hardware_verified=False,flashable=False)
        (dest/'build-receipt.json').write_text(json.dumps(report,indent=2)+'\n')
        if out.exists():
            check((out/'build-receipt.json').is_file() and
                  all((out/p.name).is_file() and sha(out/p.name)==sha(p) for p in dest.iterdir()),
                  'Choose new --output for a different build')
        else:
            out.parent.mkdir(parents=True,exist_ok=True)
            shutil.copytree(dest,out)
        print('TB520FU',len(result['objects']),'arm64e objects,',len(tests),'host suites,',result['archive_sha256'])


if __name__=='__main__':
    main()
