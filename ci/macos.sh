#!/usr/bin/env bash
# Run in an isolated macOS checkout. Never accepts a user firmware or device.
set -euo pipefail
root="$PWD"
out="$root/build/tb520fu"
work="$RUNNER_TEMP/tb520fu-work"
mkdir -p "$out"
mkdir "$work"
test "$(uname -s)" = Darwin
test "$(uname -m)" = arm64
python3 - "$work" <<'PY'
import json, pathlib, subprocess, sys
lock = json.loads(pathlib.Path('manifests/baseline.lock.json').read_text())
dest = pathlib.Path(sys.argv[1])
def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()
for repo, rev in lock['sources'].items():
    assert repo.split('/')[0] in ('UniXNU', 'apple-oss-distributions')
    path = dest / repo.split('/')[1]
    git('init', '-q', path)
    git('-C', path, 'fetch', '-q', '--depth=1', 'https://github.com/' + repo + '.git', rev)
    git('-C', path, 'checkout', '-q', '--detach', 'FETCH_HEAD')
    if git('-C', path, 'rev-parse', 'HEAD') != rev:
        sys.exit('Reference revision mismatch')
    print(repo, rev, flush=True)
PY
up="$work/UniXNU"
python3 tools/verify/platform_check.py --adt-vendor "$up" --output "$out" --dtc "$(command -v dtc)"
export JOBS=3
export XNU_AVAILABILITY_PL="$work/sdk/usr/local/libexec/availability.pl"
mkdir -p "$work/sdk" "$work/build"
make -C "$work/AvailabilityVersions" install -j"$JOBS" \
    OBJROOT="$work/build/availability" SYMROOT="$work/build/availability" \
    DSTROOT="$work/sdk" CMAKE="$(command -v cmake)" NINJA="$(command -v ninja)" \
    >"$work/availability.log" 2>&1 || { tail -n 35 "$work/availability.log"; exit 1; }
test -x "$XNU_AVAILABILITY_PL"
# Header export only. Use the generic build configuration from the pinned UniXNU tree.
xnu="$work/xnu"
for patch in "$up/patches/xnu-12377/bcm2837-machine-config.patch" \
             "$up/patches/xnu-12377/local-availability.patch" \
             "$up/profiles/os/macos-27.3-26C5035r/patches/xnu-12377/macos-machine-config.patch"; do
    git -C "$xnu" apply --check "$patch"
    git -C "$xnu" apply "$patch"
done
make -C "$xnu" installhdrs SDKROOT=macosx ARCH_CONFIGS=ARM64 \
    MACHINE_CONFIGS=BCM2837 KERNEL_CONFIGS=DEVELOPMENT \
    RC_DARWIN_KERNEL_VERSION=25.5.0 RC_ProjectSourceVersion=12377.121.6 \
    MAKEJOBS=-j"$JOBS" OBJROOT="$work/build/xnu/obj" \
    SYMROOT="$work/build/xnu/sym" DSTROOT="$work/sdk" \
    >"$work/headers.log" 2>&1 || { grep -iE 'error:|fatal:|failed|no rule to make' "$work/headers.log" | head -n 15 || true; tail -n 25 "$work/headers.log"; exit 1; }
python3 - "$work/sdk" "$out" <<'PY'
import hashlib, json, pathlib, sys
sdk, out = map(pathlib.Path, sys.argv[1:])
headers = sorted(sdk.rglob('*.h'))
if not any(p.parts[-2:] == ('mach', 'mach_types.h') for p in headers):
    sys.exit('Missing XNU mach_types.h')
digest = hashlib.sha256()
for p in headers:
    digest.update(p.relative_to(sdk).as_posix().encode() + b'\0')
    digest.update(hashlib.sha256(p.read_bytes()).digest())
receipt = dict(target='tb520fu', stage='xnu-installhdrs', headers=len(headers),
               header_manifest_sha256=digest.hexdigest(), kernel_linked=False, flashable=False)
(out/'headers-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
PY
