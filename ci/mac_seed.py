"""Assemble the accountless first-install Data seed on a disposable Mac.

Only the encrypted envelope may leave this job. The pinned system image is
downloaded independently from Apple. No tablet, personal accounts or backups.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace

from check_apple_images import load_inputs, require

VOLUME = '6DC115A8-9853-477B-B0F0-AE840C9E7961'
GIB = 3  # original offline, volatile fixture
INSTALL_GIB = 192  # 256 GB model with a dedicated unixnu partition
DARB = '5243c68ec332a227fe3680cd5da6d5a0e127035c'
PINS = {
    'scripts/make-macos-data-seed.py':'955c0c64d1dbec472c5505da5233336e6bdc90e2bfcf2b83acf75dce0efd3155',
    'scripts/seed-data-grow.py':'2c4b6da3f87fc4e148f0eb9321372bab42149b56eae0c4b1f405a900d81f1e44',
    'scripts/unixnu/ipsw.py':'459c1f7e34af13ffacab6868155de7aa486687c896e2cb101a1ad68352e2d1af',
    'drivers/DarwinBoot/Test/packed_ramdisk.py':'efb5fac21ae94dcb1aecd47da2b73a7112b487e43692ac6396858552d27a0e48',
}
TOOLS = {
    'age': ('FiloSottile/age/releases/download/v1.3.1/age-v1.3.1-darwin-amd64.tar.gz',
            '2b233301ad21ab7b1eabd9ae1198a164005fa4928fcdd745d47c39f8593209d7','age/age'),
    'ipsw': ('blacktop/ipsw/releases/download/v3.1.763/ipsw_3.1.763_macOS_x86_64.tar.gz',
             '2d5f28e30846598c8ef9b1a222e3403b98da8b3154f274d4f39a0a18fbec3dae','ipsw'),
}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def get_tools(directory,only=None):
    for name,(url,expected,member) in TOOLS.items():
        if only is not None and name not in only:
            continue
        arc=directory/(name+'.tgz')
        subprocess.run(['/usr/bin/curl','--proto','=https','--proto-redir','=https','-fsSL','--retry','2',
                        '--max-time','200','https://github.com/'+url,'-o',arc],check=True,timeout=660)
        require(digest(arc)==expected,'Changed upstream binary distribution')
        with tarfile.open(arc,'r:gz') as tar:
            files=[x for x in tar if x.isfile() and x.name.removeprefix('./')==member]
            require(len(files)==1 and files[0].size < 300<<20,'Unexpected distribution contents')
            exe=directory/name
            with tar.extractfile(files[0]) as src,exe.open('xb') as dst:
                shutil.copyfileobj(src,dst)
            exe.chmod(0o700)
        arc.unlink()


def encrypt(tool,recipient,src,out):
    require(not out.exists() and out.suffix=='.age' and re.fullmatch('age1[a-z0-9]{58}',recipient),
            'Supply a public age recipient')
    result=subprocess.run([tool,'-r',recipient,'-o',out,src],capture_output=True,timeout=120)
    require(result.returncode==0 and out.stat().st_size>src.stat().st_size,'Encryption failed')
    with out.open('rb') as f:
        require(f.readline()==b'age-encryption.org/v1\n' and f.readline().startswith(b'-> X25519 '),
                'Unexpected envelope format')


def build(tree,work,recipient,gib=INSTALL_GIB):
    require(gib in (GIB, INSTALL_GIB), 'Use a reviewed Data profile')
    require(sys.platform=='darwin' and platform.machine()=='x86_64','Need the selected macOS runner')
    require(re.fullmatch('age1[a-z0-9]{58}',recipient),'Missing public recipient')
    profile,lock=load_inputs(tree)
    boot=tree/'drivers/DarwinBoot'
    require(subprocess.check_output(['git','-C',boot,'rev-parse','HEAD'],text=True).strip()==DARB,
            'Wrong DarwinBoot')
    for path,pin in PINS.items():
        require(digest(tree/path)==pin,'Seed build input changed')
    require(lock['build']=='26C5035r' and lock['product']=='Mac17,11','Wrong template')
    sys.path[:0]=[str(tree/'scripts'),str(boot/'Test')]
    from unixnu import ipsw
    import packed_ramdisk as packed
    tree.joinpath('build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        d=Path(temp)
        get_tools(d)
        os.environ['PATH']=str(d)+os.pathsep+os.environ['PATH']
        test=d/'check'
        test.write_bytes(b'local envelope validation')
        encrypt(d/'age',recipient,test,d/'check.age')
        member=lock['components']['OS']
        profile['ipsw']['sha256']={member['name']:member['sha256']}
        free=shutil.disk_usage(d).free
        print('Pinned tools ready. Free GiB:',free//2**30,flush=True)
        require(free>member['size']+14493417472+(2<<30),'Insufficient temporary disk space')
        # Ipsw.cache is out_root/ipsw/<build>. Keep the executable d/ipsw separate.
        cache=d/'restore'
        cache.mkdir()
        ctx=SimpleNamespace(board=profile,out_root=cache)
        remote=getattr(ipsw,'Ipsw')(ctx,profile['ipsw']['url'])
        try:
            require(remote.remote and remote.stream.size==lock['ipsw_bytes'] and
                    remote.info('OS')[:2]==(member['name'],member['size']),'Unexpected restore member')
            archive=remote.extract('OS')
            require(digest(archive)==member['sha256'],'Archive verification failed')
            print('Verified OS member. Reading its original APFS contents.',flush=True)
            with open(os.devnull,'w') as mute,contextlib.redirect_stdout(mute),contextlib.redirect_stderr(mute):
                disk=remote.disk_image('OS')
            require(disk.stat().st_size==14493417472 and digest(disk)==profile['root']['os_image_sha256'],
                    'OS template disk did not match reference')
            archive.unlink()
        finally:
            remote.zip.close()
            remote.stream.close()
        print('Pristine system volume verified. Preparing first-install Data.',flush=True)
        seed=d/'data.dbr'
        result=subprocess.run(['/usr/bin/sudo','-n',sys.executable,'-B',tree/'scripts/make-macos-data-seed.py',
                               disk,seed,'--gib',str(gib),'--volume-uuid',VOLUME],
                              timeout=1350,capture_output=True)
        if result.returncode:
            output=(result.stdout+result.stderr).lower()
            stages=('hdiutil','diskutil','ditto','build/','no space left','operation not permitted',
                    'not a macos ipsw','incomplete data','no apfs','too large','not supported',
                    'permission denied','packed_ramdisk','grow.py','no such file')
            print('Data stage failed:',[s for s in stages if s.encode() in output],result.returncode)
            raise ValueError('Data template creation failed')
        info,head=packed.inspect(seed)
        require(info['packed'] and info['bytes']==gib<<30 and head[32:36]==b'NXSB','Invalid Data container')
        print('Data capacity in GiB:',gib,'packed bytes:',seed.stat().st_size,flush=True)
        audit=dict(target='TB520FU_PRC',commit=os.environ['GITHUB_SHA'],run=int(os.environ['GITHUB_RUN_ID']),
                   profile=lock['profile'],source_sha256=profile['root']['os_image_sha256'],volume_uuid=VOLUME,
                   packed=info,personalized=False,skip_setup=False,hardware_verified=False)
        bundle=d/'seed.tar'
        meta=d/'receipt.json'
        meta.write_text(json.dumps(audit,indent=2)+'\n')
        with tarfile.open(bundle,'x') as tar:
            for p in (seed,meta):
                tar.add(p,arcname=p.name,recursive=False)
        encrypt(d/'age',recipient,bundle,work/'data.tar.age')
        print('Accountless Data metadata verified. Encrypted envelope ready.',flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tree',type=Path,required=True)
    ap.add_argument('--gib', type=int, choices=(GIB, INSTALL_GIB), default=INSTALL_GIB)
    args=ap.parse_args()
    try:
        build(args.tree.resolve(strict=True),Path(os.environ['RUNNER_TEMP']).resolve(strict=True),
              os.environ.pop('DATA_RECIPIENT'),args.gib)
    except Exception as error:
        frames=__import__('traceback').extract_tb(error.__traceback__)
        print('Stopped at',type(error).__name__,[(Path(f.filename).name,f.lineno) for f in frames[-5:]])
        raise SystemExit(1) from None
