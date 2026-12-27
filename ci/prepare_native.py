"""Stage an immutable set of public inputs for the TB520FU kernel compilation."""
import argparse
import hashlib
import json
import difflib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT/'manifests/baseline.lock.json').read_bytes())
UP = 'UniXNU/UniXNU'
APPLE = 'apple-oss-distributions/'
HEADERS = 'aca3beaa3dfbd42498b42c5e5ce20a938e6554e5'  # xnu-8796.101.5
PROVIDER = ('ONLYA/corecrypto-2023','11fba65b12d8830630e248dfa8344caf8b065f26')


def git(folder, *cmd):
    return subprocess.check_output(['git', '-C', str(folder), *map(str, cmd)], text=True).strip()


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check_source(folder, commit):
    require(git(folder, 'rev-parse', 'HEAD') == commit, f'Wrong {folder.name} revision')
    require(not git(folder, 'status', '--porcelain', '--untracked-files=no', '--ignore-submodules=all'),
            f'Changed {folder.name} sources')


def prepare_lapis_pmap(xnu):
    """Keep Apple-only drivers conditional and preserve all page protection calls."""
    path=xnu/'osfmk/arm/pmap/pmap.c'
    patch=ROOT/'patches/xnu/core/0002-lapis-pmap-controllers.patch'
    expected='ec0734c24545421e9e12e14f0fccffeee7f0e36b37c7e0d30f76781c7246fa33'
    require(digest(patch)==expected and
            digest(path)=='ed74744c3663dc663d4b0ee8988b93834102db06833948b9e82d84723cb55f82',
            'Lapis pmap preimage or adapter changed')
    before=path.read_text()
    git(xnu,'apply','--check',patch)
    git(xnu,'apply',patch)
    git(xnu,'apply','--reverse','--check',patch)
    after=path.read_text()
    require(digest(path)=='a0df9476e78432350146b1e8c03df2be38bc0fec5aabdff3aaf7e016ae5f9836'
            and all(before.count(t)==after.count(t)>0 for t in
                    ('assert(', 'panic(', 'pmap_ppl_lockdown_pages(', 'pmap_ppl_unlockdown_pages(',
                     'pmap_phys_write_disable(v);', 'sart_bootstrap();')),
            'Unexpected pmap postimage')
    return expected


def prepare_pauth(xnu):
    path=ROOT/'manifests/lapis-pauth.lock.json'
    require(digest(path)=='80566ddcd6db745019b58a5efa963ef920be95c754ac68f557f7f38295fd9c31',
            'Lapis PAuth lock differs')
    lock=json.loads(path.read_bytes())
    patch=ROOT/'patches/xnu/core/0003-lapis-native-pauth.patch'
    require(lock['target']=='TB520FU_PRC' and digest(patch)==lock['patch'] and
            len(lock['files'])==11 and len(lock['headers'])==3,'Wrong PAuth source set')
    for name,(before,after) in lock['files'].items():
        require(digest(xnu/name)==before,'PAuth preimage: '+name)
    for name,value in lock['headers'].items():
        file=ROOT/'board/tb520fu/drivers'/name
        dest=xnu/'osfmk/arm64'/name
        require(not dest.exists() and digest(file)==value,'Changed PAC input '+name)
        shutil.copyfile(file,dest)
        require(digest(dest)==value,'Staging failure')
    git(xnu,'apply','--check',patch)
    git(xnu,'apply',patch)
    git(xnu,'apply','--reverse','--check',patch)
    for name,(before,after) in lock['files'].items():
        require(digest(xnu/name)==after,'PAuth postimage: '+name)
    return digest(path)


def prepare_link(up,xnu):
    path=ROOT/'manifests/lapis-link.lock.json'
    require(digest(path)=='f883a5d47e2f77196e944f4f93d496ea3b55ba04f4d3060aed0bc9acbb8fe29e',
            'Lapis link lock differs')
    spec=json.loads(path.read_bytes())
    require(spec['target']=='TB520FU_PRC' and spec['source']==LOCK['sources'][UP]
            and list(spec['patches'])==['public-missing-definitions','native-security-init'],
            'Unknown link source')
    # ml_device_is_prod_fused is x86-style engineering-sample reporting only.
    # It cannot be used to infer verified boot, attestation or hardware fuses.
    for name,h in spec['watch'].items():
        require(digest(xnu/name)==h,'Review link contract in '+name)
    uses=git(xnu,'grep','-l','-w','ml_device_is_prod_fused','--','*.c','*.cpp').splitlines()
    require(uses==['bsd/kern/kern_mib.c'],'Unexpected production status consumer')
    for name,part in spec['patches'].items():
        patch=up/'patches/xnu-12377'/(name+'.patch')
        require(digest(patch)==part['sha256'],'Link patch changed: '+name)
        for f,(before,_) in part['files'].items():
            require(digest(xnu/f)==before,'Link preimage: '+f)
        git(xnu,'apply','--check',patch)
        git(xnu,'apply',patch)
        git(xnu,'apply','--reverse','--check',patch)
        for f,(_,after) in part['files'].items():
            require(digest(xnu/f)==after,'Link postimage: '+f)
    return digest(path)


def prepare_loader_memory(up,xnu):
    """Provide RamBlock's loader range validator without enabling reclamation."""
    lock=ROOT/'manifests/lapis-loader-memory.lock.json'
    require(digest(lock)=='226267e57a8a720b3ca901762624858277bc03fe7c72fef25e8eb113871e1733',
            'Changed loader memory contract')
    spec=json.loads(lock.read_bytes())
    rel=spec['include']
    require(spec['target']=='TB520FU_PRC' and spec['source']==LOCK['sources'][UP]
            and rel=='osfmk/arm64/machine_routines.c' and digest(xnu/rel)==spec['input'],
            'Unexpected loader memory preimage')
    for row in spec['patches']:
        patch=up/'profiles/os'/LOCK['profile']/'patches/xnu-12377'/row['file']
        require(digest(patch)==row['sha256'],'Unexpected upstream loader patch')
        args=['--include='+rel,patch]
        git(xnu,'apply','--check',*args)
        git(xnu,'apply',*args)
        git(xnu,'apply','--check','--reverse',*args)
        require(digest(xnu/rel)==row['output'],'Unexpected loader memory result')
    return digest(lock)


def checkout_if_missing(dest, repository, commit, online):
    if online and not dest.exists():
        require((re.fullmatch(r'(?:UniXNU|apple-oss-distributions)/[a-zA-Z0-9_-]+', repository)
                 or (repository,commit)==PROVIDER)
                and re.fullmatch('[0-9a-f]{40}', commit), 'Unrecognized source')
        dest.mkdir()
        git(dest, 'init', '-q')
        git(dest, 'remote', 'add', 'origin', f'https://github.com/{repository}.git')
        git(dest, 'fetch', '-q', '--depth=1', 'origin', commit)
        git(dest, 'checkout', '-q', '--detach', 'FETCH_HEAD')
    check_source(dest, commit)


def prepare(work, online, link=False):
    up = work/'UniXNU'
    checkout_if_missing(up, UP, LOCK['sources'][UP], online)
    profile_path = f"profiles/os/{LOCK['profile']}/profile.toml"
    require(digest(up/profile_path) == LOCK['sha256'][profile_path], 'Profile lock mismatch')
    prof = tomllib.loads((up/profile_path).read_text())
    feeds = {s['name']:s for s in prof['source']}
    require(prof['os']['trustcache_tag'] == 'xnu-8796.101.5' and
            prof['os']['xnu_revision'] == LOCK['sources'][APPLE+'xnu'], 'Unexpected Apple profile')
    require(prof['os']['arch'] == 'arm64e' and prof['os']['target'] == 'macosx'
            and prof['os']['ios_version'] == '27.0', 'Unexpected kernel ABI')
    refs = up/'refer'
    refs.mkdir(exist_ok=True)
    sources = {**LOCK['sources'], **{APPLE+n:feeds[n]['commit']
               for n in ['IOStorageFamily','IOHIDFamily','libpthread']}}
    for name, rev in sources.items():
        if name == UP:
            continue
        key = name.split('/')[1]
        if key != 'xnu':
            require(feeds[key]['commit'] == rev and feeds[key]['git'] == f'https://github.com/{name}.git',
                    f'Wrong macOS source {key}')
        original = work/key
        checkout_if_missing(original, name, rev, online)
        source_link = refs/key
        if not source_link.exists():
            source_link.symlink_to(original, target_is_directory=True)
        require(source_link.resolve() == original, 'Conflicting XNU input path')
    checkout_if_missing(work/'headers8796', APPLE+'xnu', HEADERS, online)
    if link:
        checkout_if_missing(refs/'corecrypto-2023',*PROVIDER,online)
        sources[PROVIDER[0]]=PROVIDER[1]
    modules = ['drivers/ArmCpu', 'drivers/ArmDTPlatform', 'drivers/GopFramebuffer',
               'drivers/QcomGeniSpi', 'drivers/DarwinBoot', 'kits/XnuPrelink',
               'drivers/RamBlock', 'drivers/VirtioMmioBlock', 'kits/VerifiedRoot']
    if online:
        git(up,'submodule','update','--init','--depth=1','--',*modules)
    for name in modules:
        rev = git(up, 'ls-tree', 'HEAD', '--', name).split()[2]
        check_source(up/name, rev)
        sources[name] = rev
    series = 'board/tb520fu/kernel.series'
    require(digest(ROOT/series) == LOCK['sha256'][series], 'Series hash mismatch')
    cache = up/'.cache'
    cache.mkdir(exist_ok=True)
    xnu = cache/'xnu-work'
    if xnu.exists():
        raise RuntimeError('Select a fresh native build root. Rebuilds use the staged tree.')
    git(up, 'clone', '-q', '--no-hardlinks', refs/'xnu', xnu)
    patches = {}
    for row in (ROOT/series).read_text().splitlines():
        if not row or row.startswith('#'):
            continue
        require(re.fullmatch(r'(?:arch|os):[a-z0-9-]+', row) and row not in patches, 'Invalid series')
        part, name = row.split(':')
        base = up if part == 'arch' else (up/profile_path).parent
        path = base/'patches/xnu-12377'/(name+'.patch')
        print('Applying', row, flush=True)
        if row == 'arch:native-arm-pan':
            # The context after this insertion in UniXNU names a separate PAC patch.
            # Apply the exact PAN insertion to the public board header without that dependency.
            header = 'pexpert/pexpert/arm64/BCM2837.h'
            before = (xnu/header).read_text()
            hunk = path.read_text().splitlines(keepends=True)
            require([s for s in hunk if s.startswith('diff ')] == [f'diff --git a/{header} b/{header}\n']
                    and not any(s.startswith('-') and not s.startswith('---') for s in hunk), 'PAN diff changed')
            add = ''.join(s[1:] for s in hunk if s.startswith('+') and not s.startswith('+++'))
            anchor = '#define __ARM64_PMAP_SUBPAGE_L1__ 1\n\n'
            require(len(add.splitlines()) == 5 and before.count(anchor) == 1 and
                    '__ARM_PAN_AVAILABLE__' in add, 'Missing PAN declaration')
            after = before.replace(anchor, anchor+add)
            path2 = cache/'native-arm-pan-context.patch'
            path2.write_text(''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),
                                                         'a/'+header,'b/'+header)))
            patches['pan-context'] = digest(path2)
        else:
            path2 = path
        git(xnu, 'apply','--check',path2)
        git(xnu, 'apply',path2)
        patches[row] = digest(path)
    patches['board:lapis-pmap-controllers']=prepare_lapis_pmap(xnu)
    patches['board:lapis-pauth']=prepare_pauth(xnu)
    if link:
        patches['board:lapis-link']=prepare_link(up,xnu)
        patches['board:lapis-loader-memory']=prepare_loader_memory(up,xnu)
        from lapis_geometry import prepare_geometry
        patches['board:lapis-geometry']=prepare_geometry(up,xnu)
        from lapis_kpi import prepare_kpi
        patches['board:lapis-vfs-net']=prepare_kpi(up,xnu)
        from lapis_services import prepare_services
        patches['board:lapis-service-abi']=prepare_services(up,xnu)
        from lapis_driverkit import prepare_kit
        patches['board:lapis-driverkit']=prepare_kit(up,xnu)
        from lapis_mount import prepare_mount
        patches['board:lapis-volumes']=prepare_mount(up,xnu)
        from lapis_compat import prepare_compat
        patches['board:lapis-compat']=prepare_compat(up,xnu)
        from lapis_union import prepare_union
        patches['board:lapis-union']=prepare_union(up,xnu)
    # Feed the standard header preparer the Git blob metadata from the exact local trees.
    # Materialize only the omitted public TrustCache headers. Never query an unpinned tag.
    saved = cache/'sources'
    saved.mkdir(exist_ok=True)
    for code, prefix, original in [('driverkit-12377.121.6', 'iokit/DriverKit', work/'xnu'),
            ('driverkit-crypto-12377.121.6', 'iokit/DriverKit/crypto', work/'xnu'),
            ('trustcache-8796.101.5', 'EXTERNAL_HEADERS/TrustCache', work/'headers8796')]:
        rows = []
        for header in sorted((original/prefix).glob('*.h')):
            rel = header.relative_to(original)
            blob = git(original,'rev-parse', 'HEAD:'+rel.as_posix())
            require(git(original,'hash-object',header)==blob, 'Header content mismatch')
            target = xnu/rel
            if not target.is_file():
                require(original.name=='headers8796', 'Missing XNU header')
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(header,target)
            require(digest(target)==digest(header),'Wrong header in source tree')
            rows.append(dict(name=header.name,sha=blob,type='file'))
        require(rows, 'Empty header source')
        (saved/f'xnu-{code}.json').write_text(json.dumps(rows))
    report = dict(target='tb520fu', stage='native-inputs', sources=sources,
                  profile=LOCK['profile'], baseline=digest(ROOT/'manifests/baseline.lock.json'),
                  trustcache_headers=HEADERS, patches=patches, flashable=False)
    (work/'native-inputs.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work',required=True,type=Path)
    ap.add_argument('--fetch',action='store_true')
    ap.add_argument('--link',action='store_true')
    args=ap.parse_args()
    prepare(args.work.resolve(strict=True),args.fetch,args.link)
