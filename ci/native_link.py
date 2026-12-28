"""TB520FU native kernel inspection and single-recipient encrypted transfer."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import uuid

from mac_seed import get_tools,encrypt,require,digest
from prepare_native import PROVIDER,ROOT,UP,LOCK

SYMBOLS={'_native_tb520fu_gop_display_start','_tb710fu_cdc_start',
         '_native_source_storage_start','_tb710fu_cdc_log_tap_putc',
         '_ml_device_is_prod_fused','_pmap_pending_preemption','_corecrypto_kext_start',
         '_source_corecrypto14_original','_source_corecrypto14_start_once','_ml_static_mfree_prepare'}
OBJECTS=['IOBlockStorageDevice.late.o','NativeRamBlock.late.o','NativeUfs.late.o',
         'LapisHid.late.o','LapisInput.o','LapisConsole.o']
ARCHIVES=['LapisGOP','LapisCDC','LapisStorage','LapisBoard']


def diagnose(work):
    log=(work/'native-link.log').read_text(errors='replace')
    names=sorted(set(re.findall(r'^\s+"(_[A-Za-z0-9_$.]+)", referenced from:',log,re.M)))
    print('Unresolved in complete link',len(names),names[:100])
    lines=[s for s in log.splitlines() if re.search(r'error:|duplicate symbol|Undefined symbols|^ld: |failed$|No such file|No rule to make|^Missing |^Expected |static_if|^Error ',s)]
    for s in (lines or log.splitlines()[-12:])[:35]:
        s=re.sub(r'/(?:Users|private|home|Applications)/[^\s:]+/','<build>/',s)
        if not re.search('(?i)token|secret|authorization|recipient',s):
            print('link:',re.sub(r'[^ -~]','',s)[:240])


def image_info(path):
    data=path.read_bytes()
    magic,cpu,sub,kind,n,sz=struct.unpack_from('<6I',data)
    require((magic,cpu,sub&255,kind)==(0xfeedfacf,0x100000c,2,2) and
            1<n<1024 and 8*n<=sz<len(data)-32,'Expected arm64e MH_EXECUTE')
    off=32
    ids=[]
    strings=None
    commands=[]
    for i in range(n):
        cmd,length=struct.unpack_from('<II',data,off)
        require(length>=8 and not length%8 and off+length<=32+sz,'Bad load command')
        commands.append(cmd)
        if cmd==0x1b:
            require(length==24,'Wrong kernel UUID command')
            ids.append(str(uuid.UUID(bytes=data[off+8:off+24])))
        if cmd==2:
            require(length==24 and strings is None,'Wrong symbol table')
            strings=struct.unpack_from('<4I',data,off+8)
        off+=length
    require(off==sz+32 and len(ids)==1 and strings and 0x19 in commands,'Missing kernel metadata')
    symoff,count,stroff,size=strings
    require(0<count and symoff+count*16<=len(data) and stroff+size<=len(data),'Truncated symbol table')
    found={}
    undefined=[]
    for i in range(count):
        k,typ,sect,desc,val=struct.unpack_from('<IBBHQ',data,symoff+i*16)
        if typ&0xe0 or k==0:
            continue
        require(k<size,'Name outside string table')
        end=data.index(b'\0',stroff+k,stroff+size)
        name=data[stroff+k:end].decode(errors='replace')
        if typ&0xe==0 and typ&1:
            undefined.append(name)
        if name in SYMBOLS and typ&0xe==0xe and sect and val:
            require(name not in found,'Repeated kernel definition '+name)
            found[name]=hex(val)
    require(not undefined,'Unresolved kernel names '+str(undefined[:10]))
    require(set(found)==SYMBOLS,'Missing definitions '+str(sorted(SYMBOLS-found.keys())))
    return dict(sha256=hashlib.sha256(data).hexdigest(),bytes=len(data),uuid=ids[0],
                symbols=count,definitions=found,undefined=len(undefined),chained=0x80000034 in commands)


def build(work,recipient):
    import lapis_input,lapis_driverkit,lapis_mount,lapis_compat,lapis_union,lapis_display
    sys.path.insert(0,str(ROOT/'tools'))
    import stage_store
    lapis_input.spec()
    lapis_driverkit.kit_spec()
    from lapis_geometry import IDENTITY,geometry_spec
    from lapis_kpi import KPI_ID,EXPORTS,spec
    from lapis_services import SERVICE_ID,SERVICES,service_spec
    geometry_spec()
    spec()
    service_spec()
    lapis_compat.compatibility()
    lapis_union.union_spec()
    inputs=json.loads((work/'native-inputs.json').read_bytes())
    drivers=json.loads((work/'native-drivers.json').read_bytes())
    if drivers['display_abi'].get('profile')=='lapis-simulator-display-v2':
        import lapis_sim_display_v2
        lapis_sim_display_v2.verify_receipt(drivers['display_abi'])
    elif 'lifetime' in drivers['display_abi']:
        import lapis_sim_display
        lapis_sim_display.verify_receipt(drivers['display_abi'])
    else:
        lapis_display.verify_receipt(drivers['display_abi'])
    require(drivers['display_abi']['late']==drivers['objects'][lapis_display.OBJECTS[0]]
            and set(lapis_display.OBJECTS)<=drivers['objects'].keys(),'Display objects missing')
    require(drivers['persistent']==stage_store.evidence(work/'native-lapis/NativeRamBlock.cpp',
            work/'lapis-sources/ufs/NativeUfs.cpp'),'Wrong storage build')
    obj=json.loads((work/'kernel-objects.json').read_bytes())
    require(inputs['sources'][PROVIDER[0]]==PROVIDER[1] and inputs['sources'][UP]==LOCK['sources'][UP]
            and inputs['patches']['board:lapis-link']==digest(ROOT/'manifests/lapis-link.lock.json')
            and inputs['patches']['board:lapis-loader-memory']==digest(ROOT/'manifests/lapis-loader-memory.lock.json')
            and inputs['patches']['board:lapis-geometry']==IDENTITY
            and inputs['patches']['board:lapis-vfs-net']==KPI_ID
            and inputs['patches']['board:lapis-service-abi']==SERVICE_ID
            and inputs['patches']['board:lapis-driverkit']==lapis_driverkit.IDENTITY
            and inputs['patches']['board:lapis-volumes']==lapis_mount.MOUNT_ID
            and inputs['patches']['board:lapis-compat']==lapis_compat.COMPAT_ID
            and inputs['patches']['board:lapis-union']==lapis_union.UNION_ID
            and len(drivers['objects'])==33 and drivers['first_boot_archives']==lapis_input.ARCHIVES
            and drivers['input_abi']['manifest']==lapis_input.IDENTITY
            and drivers['input_abi']['hook']==lapis_input.HOOK_ID
            and drivers['input_abi']['parser']==lapis_input.PARSER
            and drivers['input_abi']['bus']==lapis_input.check_transport(work/'native-lapis/LapisInput.o')
            and drivers['driver_entry_points_resolved'] and not drivers['failed']
            and drivers['source_commit']==os.environ['GITHUB_SHA']
            and obj['missing_link_inputs']==0 and obj['first_link_reached'],'Unverified native inputs')
    up=work/'UniXNU'
    directory=up/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    native=directory/'mach.development.bcm2837.unstripped'
    raw=directory/(native.name+'.noctf')
    post=json.loads((directory/(native.name+'.crypto-hmac.json')).read_bytes())
    require(digest(native)==post['kernel_sha256'] and post['runtime_selftests_executed'] is False,
            'Inconsistent source POST field')
    print('Native link returned zero. Inspecting Mach-O inputs.',flush=True)
    info=image_info(native)
    rawinfo=image_info(raw)
    require(info['uuid']==rawinfo['uuid'],'Kernel and profile artifact differ')
    for kernel in [native,raw]:
        lapis_input.check_link(kernel)
        stage_store.inspect_binary(kernel)
        lapis_mount.inspect_kernel(kernel)
        symbols=subprocess.check_output(['xcrun','nm','-gUj',kernel],text=True).splitlines()
        require(all(symbols.count(n)==1 for n in stage_store.SYMBOLS),'Wrong linked storage API')
        require(all(symbols.count(n)==1 for n in EXPORTS),'Missing or duplicate VFS or DLIL definition')
        require(all(symbols.count(n)==1 for n in SERVICES),'Missing or duplicate service definition')
        lapis_compat.verify_symbols(symbols)
        lapis_display.check_link(symbols)
        lapis_union.check_binary(kernel,symbols)
        require(symbols.count(lapis_driverkit.ENTRY)==symbols.count(lapis_driverkit.HANDLER)==1,
                'DriverKit call or TB520FU console provider missing')
    print('Verified VFS / DLIL definitions:',len(EXPORTS),flush=True)
    print('Verified kernel service definitions:',len(SERVICES),flush=True)
    print('Verified Darwin 26 compatibility exports:',len(lapis_compat.SYMBOLS),flush=True)
    print('Native arm64e kernel',info['bytes'],'bytes,',info['symbols'],'symbols,',
          len(info['definitions']),'required definitions. Undefined:',info['undefined'],flush=True)
    files={'native.macho':native,'native.noctf':raw,
           **{name:work/'native-lapis'/name for name in OBJECTS}}
    total=sum(p.stat().st_size for p in files.values())
    require(0<total<450<<20,'Unexpected native output size')
    report=dict(target='TB520FU_PRC',stage='native-link',run=int(os.environ['GITHUB_RUN_ID']),
                commit=os.environ['GITHUB_SHA'],profile=LOCK['profile'],upstream=LOCK['sources'][UP],
                kernel=info,noctf=rawinfo,post=post,archive_names=lapis_input.ARCHIVES,driver_sources=drivers['objects'],
                input_abi=drivers['input_abi'],persistent=drivers['persistent'],
                display_abi=drivers['display_abi'],
                inputs=inputs,objects=obj,files={k:dict(sha256=digest(p),bytes=p.stat().st_size)
                    for k,p in files.items()},kernel_linked=True,prelinked=False,
                flashable=False,hardware_verified=False)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        d=Path(tmp)
        get_tools(d,only={'age'})
        meta=d/'receipt.json'
        meta.write_text(json.dumps(report,indent=2)+'\n')
        arc=d/'kernel.tar'
        with tarfile.open(arc,'x') as tar:
            for name,path in {**files,meta.name:meta}.items():
                require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(work),
                        'Unexpected kernel file')
                tar.add(path,arcname=name,recursive=False)
        encrypt(d/'age',recipient,arc,work/'kernel.tar.age')
    print('Encrypted native output prepared. No prelink or hardware claims.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work',type=Path,required=True)
    ap.add_argument('--diagnose',action='store_true')
    a=ap.parse_args()
    root=a.work.resolve(strict=True)
    if a.diagnose:
        diagnose(root)
    else:
        build(root,os.environ.pop('KERNEL_RECIPIENT'))
