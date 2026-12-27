"""Build a TB520FU platform DTB and check the UniXNU macOS ADT interface.

No physical memory layout can be inferred from the installed RAM capacity.
Generate the test ADT in memory only. No bootable payload is produced here.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import plistlib
import zlib
from tempfile import TemporaryDirectory
import tomllib

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / 'manifests/baseline.lock.json'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decode_adt(data):
    """Reject duplicates, truncation, malformed property lengths and trailing bytes."""
    pos = 0
    result = {}

    def take(n):
        nonlocal pos
        require(0 <= n <= len(data) - pos, 'ADT field outside input')
        pos += n
        return data[pos - n:pos]

    def read(parent, depth):
        require(depth < 64, 'Excessive ADT depth')
        count, children = struct.unpack('<II', take(8))
        props = {}
        for _ in range(count):
            raw, length = struct.unpack('<32sI', take(36))
            name, sep, tail = raw.partition(b'\0')
            require(name and sep and not any(tail) and name not in props, 'Invalid or repeated ADT key')
            props[name] = take(length)
            require(not any(take(-length % 4)), 'Invalid ADT padding')
        label = props.get(b'name', b'')
        require(len(label) > 1 and label.endswith(b'\0') and b'\0' not in label[:-1]
                and b'/' not in label, 'Bad ADT node name')
        name = label[:-1].decode('ascii')
        path = parent + '/' + name if depth else ''
        require(depth or name == 'device-tree', 'Bad ADT root')
        require(path not in result, 'Duplicate ADT path')
        result[path] = props
        for _ in range(children):
            read(path, depth + 1)

    read('', 0)
    require(pos == len(data), 'Bytes after the ADT')
    return result


def verify_adt(data, *, volume_uuid=None):
    nodes = decode_adt(data)
    for path in ('/arm-io', '/arm-io/intc', '/arm-io/timer', '/cpus', '/chosen',
                 '/psci', '/options', '/defaults'):
        require(path in nodes, f'Missing ADT node {path}')
    require(nodes[''][b'model'] == b'Mac17,11\0' and
            b'lenovo,tb520fu' in nodes[''][b'compatible'].split(b'\0'), 'Wrong board / profile')
    require(nodes['/arm-io'][b'ranges'] == struct.pack('<3Q', 0, 0x17000000, 0x1000000),
            'Wrong SM8650 GIC window')
    gic = nodes['/arm-io/intc']
    require(gic[b'compatible'] == b'arm,gic-v3\0', 'Wrong GIC version')
    require(gic[b'reg'] == struct.pack('<4Q', 0x100000, 0x10000, 0x180000, 0x200000),
            'Incorrect distributor or redistributor')
    require(gic[b'redistributor-stride'] == struct.pack('<Q', 0x40000), 'Wrong redistributor stride')
    require(gic[b'interrupt-controller'] == b'' and gic[b'#interrupt-cells'] == struct.pack('<I', 3),
            'Invalid interrupt-controller binding')
    timer = nodes['/arm-io/timer']
    require(timer[b'interrupt-parent'] == gic[b'phandle'] and
            timer[b'clock-frequency'] == struct.pack('<I', 19200000), 'Unexpected timer binding')
    require(timer[b'interrupts'] == struct.pack('<12I', 1,13,0xff08, 1,14,0xff08,
                                               1,11,0xff08, 1,12,0xff08), 'Wrong timer PPIs')
    chosen = nodes['/chosen']
    proxy = chosen[b'nvram-proxy-data']
    require(len(proxy) == 8192 and chosen[b'nvram-bank-size'] == struct.pack('<I', len(proxy))
            and chosen[b'nvram-bank-count'] == struct.pack('<I', 1)
            and chosen[b'nvram-current-bank'] == bytes(4)
            and struct.unpack_from('<I', proxy, 16)[0] == zlib.adler32(proxy[20:]),
            'Invalid NVRAM proxy')
    if volume_uuid is not None:
        matching = chosen[b'root-matching']
        require(matching.endswith(b'\0') and b'\0' not in matching[:-1], 'Malformed root matching')
        item = plistlib.loads(b'<plist version="1.0">' + matching[:-1] + b'</plist>')
        require(item == {'IOProviderClass': 'IOMedia', 'IOPropertyMatch': {'UUID': volume_uuid}}
                and chosen[b'boot-uuid'] == chosen[b'apfs-preboot-uuid'] == volume_uuid.encode() + b'\0',
                'Root volume UUID mismatch')
    require(nodes['/psci'][b'method'] == b'smc\0', 'Unexpected PSCI method')
    require(len([p for p in nodes if p.startswith('/cpus/')]) == 8, 'Wrong core count')
    for n, kind in enumerate(['a520'] * 2 + ['a720'] * 5 + ['x4']):
        cpu = nodes[f'/cpus/cpu{n}']
        require(cpu[b'reg'] == struct.pack('<I', n << 8) and
                cpu[b'cluster-type'] == struct.pack('<I', ord('E' if n < 2 else 'P')) and
                cpu[b'compatible'] == f'arm,cortex-{kind}\0'.encode() and
                cpu[b'timebase-frequency'] == struct.pack('<I', 19200000) and
                cpu[b'state'] == (b'waiting\0' if n else b'running\0'), f'CPU {n} mismatch')
    return len(nodes)


def run_build(vendor, output, dtc):
    lock = json.loads(LOCK.read_text(encoding='utf-8'))
    require(lock['target'] == 'tb520fu' and lock['profile'] == 'macos-27.3-26C5035r',
            'Only TB520FU and its selected macOS build are accepted')
    rev = subprocess.check_output(['git', '-C', vendor, 'rev-parse', 'HEAD'], text=True).strip()
    require(rev == lock['sources']['UniXNU/UniXNU'], 'Unexpected UniXNU revision')
    name = 'board/tb520fu/platform.dts'
    source = ROOT / name
    require(sha(source) == lock['sha256'][name], 'Board input differs from lock')
    profile = 'profiles/os/' + lock['profile'] + '/profile.toml'
    for file in ('scripts/unixnu/devicetree.py', profile):
        require(sha(vendor / file) == lock['sha256'][file], f'Unexpected input: {file}')
    settings = tomllib.loads((vendor / profile).read_text(encoding='utf-8'))
    require(settings['os']['xnu_revision'] == lock['sources']['apple-oss-distributions/xnu']
            and settings['os']['arch'] == 'arm64e' and settings['os']['target'] == 'macosx'
            and settings['kernel']['prelink']['kernelcache_sha256'] == lock['kernelcache_sha256'],
            'macOS profile inputs differ from the lock')
    sys.path.insert(0, str(vendor / 'scripts'))
    from unixnu import devicetree
    require(Path(devicetree.__file__).resolve() == (vendor / 'scripts/unixnu/devicetree.py').resolve(),
            'Unexpected ADT generator')
    output.mkdir(parents=True, exist_ok=True)

    def compile_dts(src, obj):
        subprocess.run([dtc, '-I', 'dts', '-O', 'dtb', '-o', obj, src], check=True, timeout=30)

    with TemporaryDirectory() as temporary:
        temp = Path(temporary)
        board = temp / 'platform.dtb'
        compile_dts(source, board)
        require(sha(board) == lock['sha256']['platform.dtb'], 'Compiled platform DTB differs from lock')
        try:
            devicetree.generate(board, settings)
        except devicetree.Error as exc:
            require('one contiguous DRAM range' in str(exc), f'Unexpected ADT error: {exc}')
        else:
            raise ValueError('Unverified RAM should prevent ADT generation')
        # This intentionally synthetic RAM range exists only in a disposable unit-test file.
        # It cannot make the hardware-only DTB eligible for packaging.
        fixture = temp / 'synthetic.dts'
        fixture.write_text(source.read_text('utf-8') +
            '\n/ { memory@1000000000 { device_type = "memory"; '
            'reg = <0x10 0x0 0x0 0x10000000>; }; };\n', encoding='utf-8')
        synthetic = temp / 'synthetic.dtb'
        compile_dts(fixture, synthetic)
        adt = devicetree.generate(synthetic, settings)
        count = verify_adt(adt, volume_uuid=settings['root']['os_volume_uuid'])
        (output / 'platform.dtb').write_bytes(board.read_bytes())
    receipt = dict(target=lock['target'], profile=lock['profile'], unixnu=rev,
                   stage='hardware-subset', platform_sha256=sha(output / 'platform.dtb'),
                   manifest_sha256=sha(LOCK), test_adt_nodes=count, memory_map_verified=False,
                   production_adt=False, kernel_linked=False, flashable=False)
    (output / 'build-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', 'utf-8')
    print(f'TB520FU: DTB validated, {count} nodes checked in memory using test RAM only.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adt-vendor', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--dtc', type=Path, required=True)
    args = parser.parse_args()
    run_build(args.adt_vendor.resolve(), args.output.resolve(), args.dtc.resolve())
