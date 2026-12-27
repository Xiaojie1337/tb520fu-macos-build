"""Check whether Apple's native disk-image reader recognizes the pinned Mac restore components.

Only public inputs downloaded on the disposable macOS host are used.
There is no artifact upload. No disk is mounted or modified.
"""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load_inputs(tree):
    baseline = json.loads((ROOT / 'manifests/baseline.lock.json').read_bytes())
    lock = json.loads((ROOT / 'manifests/apple.lock.json').read_bytes())
    revision = subprocess.check_output(['git', '-C', tree, 'rev-parse', 'HEAD'], text=True).strip()
    require(revision == baseline['sources']['UniXNU/UniXNU'], 'Framework revision changed')
    require(lock['profile'] == baseline['profile'], 'Wrong OS profile')
    rel = 'profiles/os/' + lock['profile'] + '/profile.toml'
    data = (tree / rel).read_bytes()
    require(hashlib.sha256(data).hexdigest() == baseline['sha256'][rel], 'Changed profile')
    profile = tomllib.loads(data.decode())
    spec = profile['ipsw']
    parsed = urlsplit(spec['url'])
    require((parsed.scheme, parsed.netloc) == ('https', 'updates.cdn-apple.com'), 'Wrong source')
    require(spec['build'] == lock['build'] and spec['product'] == lock['product'], 'Wrong build')
    return profile, lock


def apple_reader(path, expected):
    """hdiutil returns the attached whole-disk identifier in its plist."""
    cmd = ['/usr/bin/hdiutil']
    result = subprocess.run(cmd + ['attach', '-nomount', '-readonly', '-plist', str(path)],
                            input=b'', capture_output=True, timeout=420)
    if result.returncode:
        # Do not echo tool output, file paths, archive contents or device identifiers.
        known = (b'image not recognized', b'no mountable file systems', b'authentication error',
                 b'no such file', b'not supported', b'permission denied', b'resource busy',
                 b'not a disk image', b'operation not permitted', b'no disk image specified')
        reason = next((x.decode() for x in known if x in result.stderr.lower()), 'unavailable')
        return dict(attached=False, returncode=result.returncode, reason=reason, verified=False)
    entities = plistlib.loads(result.stdout)['system-entities']
    nodes = [item.get('dev-entry', '') for item in entities]
    devices = [x for x in nodes if re.fullmatch(r'/dev/disk[0-9]+', x)]
    print('DiskImages physical and synthesized whole-disk node count', len(devices), flush=True)
    require(devices, 'No whole disk in the Apple attach result')
    # The first whole disk is the backing image. APFS may also synthesize a second
    # disk for its container. Match the selection made in unixnu/userdata.py.
    device = devices[0]
    try:
        sha = hashlib.sha256()
        length = 0
        raw = device.replace('/dev/disk', '/dev/rdisk')
        with open(raw, 'rb', buffering=0) as stream:
            while block := stream.read(8 << 20):
                sha.update(block)
                length += len(block)
                require(length <= 16 << 30, 'Disk image exceeds safety bound')
        return dict(attached=True, size=length, verified=sha.hexdigest() == expected)
    except OSError as exc:
        return dict(attached=True, errno=exc.errno, verified=False)
    finally:
        subprocess.run(cmd + ['detach', device], capture_output=True, check=True, timeout=90)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, required=True)
    opts = parser.parse_args()
    require(sys.platform == 'darwin', 'Use an Apple host')
    tree = opts.tree.resolve(strict=True)
    profile, lock = load_inputs(tree)
    sys.path.insert(0, str(tree / 'scripts'))
    from unixnu import ipsw
    Archive = getattr(ipsw, 'Ipsw')
    reports = {}
    # App is the plaintext control, followed by the two archive components.
    for name, component in [('app', 'Cryptex1,AppOS'), ('systemos', 'Cryptex1,SystemOS'), ('os', 'OS')]:
        with tempfile.TemporaryDirectory(prefix='apple-read-') as folder:
            out = Path(folder)
            ctx = SimpleNamespace(board=profile, out_root=out)
            source = Archive(ctx, profile['ipsw']['url'])
            try:
                member = lock['components'][component]
                require(source.remote and source.stream.size == lock['ipsw_bytes'], 'Wrong remote size')
                require(source.info(component)[:2] == (member['name'], member['size']), 'Member mismatch')
                require(shutil.disk_usage(out).free >= member['size'] + (2 << 30), 'Insufficient temporary storage')
                file = source.extract(component)
                with file.open('rb') as stream:
                    require(hashlib.file_digest(stream, 'sha256').hexdigest() == member['sha256'],
                            'Component SHA-256 mismatch')
                reports[name] = apple_reader(file, profile['root'][name + '_image_sha256'])
                print('TB520FU-READ', name, json.dumps(reports[name]), flush=True)
                if name == 'app':
                    require(reports[name]['attached'], 'Unable to attach the APFS control disk')
            finally:
                source.zip.close()
                source.stream.close()
    require(all(report['verified'] for report in reports.values()), 'Apple host did not expose all raw disks')


if __name__ == '__main__':
    main()
