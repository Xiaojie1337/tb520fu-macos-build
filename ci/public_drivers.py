"""Export only the reviewed TB520FU modules. Run the same checks on downloaded bytes."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from stage_drivers import REF, UP, GENI, BOARD, check, sha
from verify.macho_archive import read_members, verify

SOURCES = (
    'geni/GeniSpi.c', 'package/Tb710fuInput/Tb710fuNvt.c', 'package/Tb710fuInput/Tb710fuHid.c',
    'package/Tb710fuAudio/Tb710fuAcf.c', 'package/Tb710fuPower/Tb710fuBattmgr.c',
    'board/LapisBoard.c', 'board/LapisCpu.cpp', 'board/LapisTouch.c', 'board/LapisConsole.cpp',
)
HEADERS = (
    'geni/GeniSpi.h', 'package/Tb710fuInput/Tb710fuNvt.h','package/Tb710fuInput/Tb710fuHid.h',
    'package/Tb710fuAudio/Tb710fuAcf.h','package/Tb710fuPower/Tb710fuBattmgr.h',
    'package/GopDisplayLayout.h','package/Tb710fuUsbCdc/CdcHardware.h',
    'package/Tb710fuUsbCdc/AppsSmmu.h','package/Tb710fuPowerPolicy.h',
    'board/LapisBoard.h','board/LapisTouch.h',
)
NAMES = tuple(Path(s).stem+'.o' for s in SOURCES)
LICENSE_SHA = '45e326bc5ca67488a547a30fbb713f1303d2770b3340443ebcf38717a62534f9'
ARCHIVE = 'libTB520FUDrivers.a'
FILES = (ARCHIVE,'LICENSE.txt','build-receipt.json')
NOTICE = f"""TB520FU Lapis board drivers - development objects for arm64e.
Source revisions and attribution
  TB520FU contributors, Lapis board, CPU, touch and EFI console
  limingerf/UniXNU-tb710fu contributors at {REF}
  UniXNU/QcomGeniSpi at {GENI}
All included driver sources identify BSD-2-Clause-Patent.
Only the driver objects listed in build-receipt.json are included.
A kernel, device firmware and a boot image are required separately.

""".encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_object(data):
    check(32<len(data)<2**20,'Unexpected object size')
    magic,cpu,sub,kind,ncmds,size=struct.unpack_from('<6I',data)
    check((magic,cpu,sub & 255,kind)==(0xfeedfacf,0x100000c,2,1) and
          0<ncmds<100 and size+32<=len(data),'Wrong Mach-O target')
    at=32
    versions=[]
    for _ in range(ncmds):
        check(at+8<=32+size, 'Truncated load command')
        cmd,n=struct.unpack_from('<II',data,at)
        check(n%8==0 and n>=8 and at+n<=32+size,'Invalid load command')
        if cmd==0x32:
            check(n>=24,'Truncated platform record')
            versions.append(struct.unpack_from('<II',data,at+8))
        at+=n
    check(at==32+size and versions==[(2,27<<16)],'Wrong driver deployment')
    for root in (b'Users',b'home',b'private'):
        check(b'/'+root+b'/' not in data,'Absolute path in driver')
    for marker in (b'__DWARF',b'__LLVM',b'__bitcode',b'__debug_',
                   b'/Applications/',b'/Volumes/',b'/var/folders/',b'/mnt/',b'/opt/',b'/tmp/',
                   b'github_pat'+b'_',b'gh'+b'p_',b'-----'+b'BEGIN',b'TB520_ZUXOS',b'RootPolicies'):
        check(marker not in data,'Non-distributable metadata in driver')


def inspect(blobs,commit,run):
    check(set(blobs)==set(FILES),'Wrong distribution inventory')
    check(re.fullmatch('[0-9a-f]{40}',commit) and re.fullmatch('[1-9][0-9]*',str(run)),'Wrong build ID')
    check(blobs['LICENSE.txt'].startswith(NOTICE) and
          digest(blobs['LICENSE.txt'][len(NOTICE):])==LICENSE_SHA,'Wrong license')
    members,nsymbols=read_members(blobs[ARCHIVE],NAMES)
    for data in members.values():
        check_object(data)
    return dict(target='TB520FU_PRC',stage='redistributable-drivers',abi='arm64e-apple-ios27.0',
                source_commit=commit,run_id=str(run),reference=REF,framework=UP,geni=GENI,
                members={name:digest(data) for name,data in members.items()},symbols=nsymbols,
                archive_sha256=digest(blobs[ARCHIVE]),license_sha256=digest(blobs['LICENSE.txt']),
                kernel_linked=False,prelinked=False,device_verified=False,flashable=False)


def check_bundle(blobs,commit,run):
    receipt=inspect(blobs,commit,run)
    check(blobs['build-receipt.json']==(json.dumps(receipt,indent=2)+'\n').encode(),'Driver receipt differs')
    return receipt


def export(work,report):
    src=work/'lapis-sources'
    dest=work/'native-lapis'
    check(report['target']=='TB520FU_PRC' and report['abi']=='arm64e-apple-ios27.0' and
          report['driver_entry_points_resolved'] and not report['failed'],'Incomplete driver audit')
    commit=report['source_commit']
    run=os.environ['GITHUB_RUN_ID']
    check(os.environ['GITHUB_SHA']==commit,'Build revision changed')
    for name in (*SOURCES,*HEADERS):
        file=BOARD/Path(name).name if name.startswith('board/') else src/name
        check(b'SPDX-License-Identifier: BSD-2-Clause-Patent' in file.read_bytes()[:300],
              'Review source license for '+name)
    objects=[]
    for name,obj in zip(SOURCES,NAMES):
        file=dest/obj
        check(not file.is_symlink() and sha(file)==report['objects'][Path(name).name],'Changed driver '+obj)
        check_object(file.read_bytes())
        objects.append(file)
    with tempfile.TemporaryDirectory(dir=work) as folder:
        archive=Path(folder)/ARCHIVE
        tool=['xcrun','libtool','-static','-o'] if sys.platform=='darwin' else ['llvm-ar','--format=darwin','rcsD']
        subprocess.run([*tool,archive,*objects],env=dict(os.environ,ZERO_AR_DATE='1'),
                       timeout=60,check=True)
        verify(archive,objects)
        blobs={ARCHIVE:archive.read_bytes(),'LICENSE.txt':NOTICE+(src/'geni/LICENSE').read_bytes(),
               'build-receipt.json':b''}
    receipt=inspect(blobs,commit,run)
    blobs['build-receipt.json']=(json.dumps(receipt,indent=2)+'\n').encode()
    check_bundle(blobs,commit,run)
    public=work/'public-drivers'
    public.mkdir()
    for name,value in blobs.items():
        (public/name).write_bytes(value)
    check_bundle({p.name:p.read_bytes() for p in public.iterdir()},commit,run)
    print('Reviewed public driver archive:',receipt['archive_sha256'],len(objects),'members')
