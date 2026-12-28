#!/usr/bin/env bash
# TB520FU kernel compile pass. The first link lacks the external archives by design.
set -euo pipefail
work="$(cd "${1:?Supply a prepared kernel workspace}" && pwd)"
target="${2:-objects}"
phase="${3:-all}"
case "$target:$phase" in
    objects:all|drivers:all|link:all|link:bootstrap|link:provider|link:namespace|link:platform|link:kernel|link:inspect) ;;
    *) echo 'Unknown kernel target or phase'; exit 2 ;;
esac
ci_dir="$(cd "$(dirname "$0")" && pwd)"
cd "$work/UniXNU"
test -s "$work/native-inputs.json"
export UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0 UNIXNU_XNU_TARGET=macosx
export UNIXNU_XNU_DARWIN=25.5.0 UNIXNU_XNU_VERSION=12377.121.6
export UNIXNU_XNU_COMMIT=ac9718fb1af618d5ce8678d0dc6e8a58f252216f
export UNIXNU_DRIVERKIT_TAG=xnu-12377.121.6 UNIXNU_TRUSTCACHE_TAG=xnu-8796.101.5
export UNIXNU_LIBPTHREAD_COMMIT=1f4f5265b319111142f1bf3a27d4484ef5a98314
export UNIXNU_IOSTORAGEFAMILY_COMMIT=7edb88fbae296fb7c8ce2f64e115e116e566d51c
export UNIXNU_PATCH_LIST="$work/native-inputs.json" UNIXNU_GENERATED_DIR="$PWD/build/generated"
mkdir -p "$UNIXNU_GENERATED_DIR"
export XNU_BOOTSTRAP=1 XNU_BOOT_PROGRESS=0 ZERO_AR_DATE=1
export XNU_ARM_DT_PLATFORM=1 XNU_ARMCPU=1 XNU_NATIVE_ARCH_TIMER=1 XNU_NATIVE_PAN=1
export XNU_SOURCE_CORECRYPTO14=1 XNU_SOURCE_PTHREAD=1 XNU_CRYPTO_BOOTSTRAP=source
export XNU_KERNEL_CHAINED_FIXUPS=1
if [ "${2:-objects}" = link ]; then
    export XNU_SOURCE_STORAGE=1 XNU_NATIVE_UFS=0 XNU_NATIVE_RAM_BLOCK=1
    export XNU_DT_PANIC_REGION=1
fi
# Append the board selector to the baseline's own defaults.
export XNU_EXTRA_CFLAGS="$(python3 - <<'PY'
from pathlib import Path
import re
text=Path('scripts/build-xnu-4k-baseline.sh').read_text()
defaults=re.findall(r'^EXTRA_CFLAGS=\$\{XNU_EXTRA_CFLAGS:-(.+)\}$',text,re.M)
if len(defaults)!=1 or not all(x.startswith('-Wno-') for x in defaults[0].split()):
    raise SystemExit('Review upstream warning defaults')
print(defaults[0]+' -DXNU_LAPIS_SM8650=1')
PY
)"
[[ "$XNU_EXTRA_CFLAGS" == *-DXNU_LAPIS_SM8650=1 ]]
export JOBS="${JOBS:-3}"
export PYTHONPATH="$PWD/scripts"
if [ "$(uname -s)" = Linux ]; then
    eval "$(python3 - <<'PY'
from pathlib import Path
from types import SimpleNamespace
import shlex
from unixnu.kernel import linux_env
env = linux_env(SimpleNamespace(tree=Path.cwd()))
for k,v in env.items():
    if k not in ('DARWIN_TRIPLE', 'CROSS_EXTRA_FLAGS', 'UNIXNU_SDK_VERSION'):
        print('export ' + k + '=' + shlex.quote(v))
PY
)"
    export DARWIN_TRIPLE=arm64e-apple-ios27.0 UNIXNU_SDK_VERSION=27.0
    unset CROSS_EXTRA_FLAGS
    export TB520FU_SETUP_ROOT="$PWD/build/xnu"
    export HOST_CODESIGN="$ci_dir/verify_linux_setup.py"
    for dir in obj ios-obj; do
        for name in config decomment installfile kextsymboltool replacecontents setsegname; do
            exe="$TB520FU_SETUP_ROOT/$dir/SETUP/$name/$name"
            if [ -x "$exe" ]; then
                "$HOST_CODESIGN" -s - "$exe"
            fi
        done
    done
fi
if [[ "$phase" = all || "$phase" = bootstrap ]]; then
# Preserve the compiler result and diagnostics. A failed object is never treated as a kernel.
export MAKEFLAGS=-k
code=0
bash scripts/build-xnu-4k-baseline.sh >"$work/kernel-compile.log" 2>&1 || code=$?
printf 'XNU first pass returned %s\n' "$code"
python3 - "$work" "$code" <<'PY'
from pathlib import Path
import sys,json,re,hashlib,collections
from kernel_target import check_object
work=Path(sys.argv[1])
obj = Path('build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837')
records = [obj/'iokit/DEVELOPMENT/IOPlatformExpert.cpo',obj/'osfmk/DEVELOPMENT/startup.o',
           obj/'osfmk/DEVELOPMENT/prng_random.o']
log = (work/'kernel-compile.log').read_text(errors='replace')
errors = [s for s in log.splitlines() if re.search(r'\b(fatal )?error:|No rule to make|command not found|No such file or directory|Undefined symbols',s)]
def public(line):
    return re.sub(r'/(?:Users|private|home)/[^\s:]+/', '<work>/', line)[:260]
counts=collections.Counter()
for f in obj.rglob('*'):
    if f.suffix in ('.o','.cpo') and f.is_file():
        counts[f.relative_to(obj).parts[0]]+=1
report=dict(target='tb520fu',stage='kernel-objects',make_exit=int(sys.argv[2]),objects=dict(counts),
            selected={},kernel_linked=False,prelinked=False,flashable=False)
source=json.loads((work/'native-inputs.json').read_bytes())
if 'board:lapis-geometry' in source['patches']:
    definition_checks={'start.o':('-u','_lapis_bootstrap_user_l0'),
                       'arm_vm_init.o':('-U','_lapis_bootstrap_user_l0'),
                       'pmap.o':('-U','_lapis_kernel_pt_attr'),
                       'stack.o':('-U','_unixnu_kernel_stack_shift')}
    import subprocess
    report['translation_inputs']={}
    for unit,(mode,symbol) in definition_checks.items():
        files=list(obj.rglob(unit))
        if len(files)!=1:
            raise SystemExit('Missing or duplicate translation unit '+unit)
        symbols=subprocess.check_output(['xcrun','nm','-g','-j',mode,files[0]],text=True)
        if symbols.splitlines().count(symbol)!=1:
            raise SystemExit('Missing reference or definition '+unit+' '+symbol)
        report['translation_inputs'][unit]=hashlib.sha256(files[0].read_bytes()).hexdigest()
    print('Checked bootstrap L0, split pmap geometry and actual guarded-stack provider')
report['board_pmap_patch']=source['patches']['board:lapis-pmap-controllers']
report['board_pauth_lock']=source['patches']['board:lapis-pauth']
report['auth_objects']={}
for unit in ('locore.o','start.o','pcb.o','machine_routines.o','machine_routines_asm.o','status.o'):
    f=obj/'osfmk/DEVELOPMENT'/unit
    if f.is_file():
        data=f.read_bytes()
        check_object(data,unit)
        report['auth_objects'][unit]=hashlib.sha256(data).hexdigest()
print('Lapis PAuth objects:',sorted(report['auth_objects']))
fl=obj/'link.filelist'
rows=[s.strip() for s in fl.read_text().splitlines() if s.strip()] if fl.is_file() else []
missing=[s for s in rows if not Path(s).is_file()]
report['link_inputs']=len(rows)
report['missing_link_inputs']=len(missing)
print('First link inputs',len(rows),'missing',len(missing),[Path(p).name for p in missing[:12]])
report['first_link_reached']='Undefined symbols' in log or int(sys.argv[2])==0
if 'Undefined symbols' in log:
    names=sorted(set(re.findall(r'^\s+"(_[A-Za-z0-9_$.]+)", referenced from:',log,re.M)))
    print('Unresolved at first link',len(names),names[:85])
report['pmap_object']=None
matches=list(obj.rglob('pmap.o'))
if len(matches)==1:
    data=matches[0].read_bytes()
    check_object(data,'pmap.o')
    report['pmap_object']=hashlib.sha256(data).hexdigest()
print('Lapis pmap.o present:',bool(report['pmap_object']))
for p in records:
    if p.is_file() and Path(str(p)+'.json').is_file():
        data = p.read_bytes()
        check_object(data, str(p))
        report['selected'][p.name]=hashlib.sha256(data).hexdigest()
(work/'kernel-objects.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report))
if errors:
    seen=set()
    for line in errors:
        match=re.search(r'([^/ :]+\.(?:c|cpp|s|S|h)):\d+:',line)
        source=match[1] if match else public(line)[:48]
        if source in seen and not re.search(r'(?:[Ll]apis|pmap\.c|machine_routines|locore\.s|\.s:\d+:|macr[o] instantiation|instantiation>)',line): continue
        print(public(line))
        seen.add(source)
        if len(seen)>=55: break
if len(report['selected']) != len(records):
    print('\n'.join(public(s) for s in log.splitlines()[-10:]))
    raise SystemExit('The required TB520FU driver compilation records are incomplete')
PY
if [ "${2:-objects}" = drivers ]; then
    python3 scripts/build-arm-driver.py ArmDTPlatform
    python3 scripts/build-arm-driver.py ArmCpu
    # Only the two real compile records are prerequisites for this independent
    # driver target. The unmodified make code remains in both receipts.
    python3 "$ci_dir/native_drivers.py" --work "$work"
    exit 0
fi
if grep -E '(fatal )?error:|No rule to make|command not found|No such file or directory' "$work/kernel-compile.log" | grep -Ev 'clang[^ ]*: error: linker command failed' >"$work/actual-errors.log"; then
    echo "Some kernel compilation units failed. The component test is not a kernel link."
    exit 1
fi
python3 - "$work/kernel-objects.json" <<'PY'
import sys,json
from pathlib import Path
info=json.loads(Path(sys.argv[1]).read_bytes())
if (not info['pmap_object'] or len(info['auth_objects'])!=6 or not info['first_link_reached']
        or info['link_inputs']==0 or info['missing_link_inputs']):
    raise SystemExit('Partial native kernel inputs. No component link attempted.')
PY
if [ "$code" -ne 0 ] && ! grep -q 'Undefined symbols' "$work/kernel-compile.log"; then
    echo "XNU did not reach the expected first link."
    exit "$code"
fi
unset MAKEFLAGS
if [ "$target" = link ]; then
    python3 scripts/prepare-storage-headers.py
fi
fi
test -s "$work/kernel-objects.json"
if [ "$target" = link ]; then
    if [[ "$phase" = all || "$phase" = provider ]]; then
        python3 scripts/build-corecrypto-14.py
    fi
    if [[ "$phase" = all || "$phase" = namespace ]]; then
        python3 scripts/build-corecrypto-14.py --namespace
    fi
fi
if [[ "$phase" = all || "$phase" = platform ]]; then
    python3 scripts/build-arm-driver.py ArmDTPlatform
    python3 scripts/build-arm-driver.py ArmCpu
    python3 scripts/build-libpthread-kernel.py
    if [ "$target" = link ]; then
        python3 "$ci_dir/native_drivers.py" --work "$work" --sim-display-v2
    fi
fi
if [[ "$target" = link && ( "$phase" = all || "$phase" = kernel ) ]]; then
    test -s "$work/native-drivers.json"
    export XNU_BOOTSTRAP=0
    export XNU_EXTRA_LD_ARCHIVES=""
    for group in LapisGOP LapisCDC LapisStorage LapisBoard LapisInput; do
        lib="$work/native-lapis/lib$group.a"
        test -s "$lib"
        XNU_EXTRA_LD_ARCHIVES="$XNU_EXTRA_LD_ARCHIVES -Wl,-force_load,$lib"
    done
    echo "Linking the native TB520FU kernel with the five first-boot libraries including HID"
    if ! bash scripts/build-xnu-4k-baseline.sh >"$work/native-link.log" 2>&1; then
        python3 "$ci_dir/native_link.py" --work "$work" --diagnose
        exit 1
    fi
fi
if [[ "$target" = link && ( "$phase" = all || "$phase" = inspect ) ]]; then
    test -s "$work/native-link.log"
    python3 "$ci_dir/native_link.py" --work "$work"
fi
