#!/usr/bin/env python3
"""Produce and verify detached local signatures for XNU's six Linux ELF build tools only.

These ephemeral signatures never apply to any Mach-O object, image or device.
The public key is retained for checking the generated host executable.
"""
import os
from pathlib import Path
import subprocess
import sys

TOOLS = {'config', 'decomment', 'installfile', 'kextsymboltool', 'replacecontents', 'setsegname'}


def check(path):
    root = Path(os.environ['TB520FU_SETUP_ROOT']).resolve(strict=True)
    path = path.resolve(strict=True)
    if (sys.platform != 'linux' or path.name not in TOOLS or path.parent.name != path.name
            or path.parent.parent.name != 'SETUP' or path.parent.parent.parent.parent != root
            or path.parent.parent.parent.name not in ('obj', 'ios-obj')):
        raise ValueError('Expected a locally built XNU SETUP executable')
    with path.open('rb') as exe:
        if exe.read(6) != b'\x7fELF\x02\x01':
            raise ValueError('Only host ELF64 tools are accepted')
    pub, sig = path.with_suffix('.host.pub'), path.with_suffix('.host.sig')
    if pub.is_symlink() or sig.is_symlink():
        raise ValueError('Invalid evidence path')
    if not pub.exists() or not sig.exists() or max(pub.stat().st_mtime_ns, sig.stat().st_mtime_ns) < path.stat().st_mtime_ns:
        key = subprocess.check_output(['/usr/bin/openssl','genpkey','-algorithm','Ed25519'])
        subprocess.run(['/usr/bin/openssl','pkey','-pubout','-out',pub],input=key,check=True)
        subprocess.run(['/usr/bin/openssl','pkeyutl','-sign','-rawin','-inkey','/dev/stdin',
                        '-in',path,'-out',sig],input=key,check=True)
    subprocess.run(['/usr/bin/openssl','pkeyutl','-verify','-rawin','-pubin','-inkey',pub,
                    '-in',path,'-sigfile',sig],check=True,stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    if sys.argv[1:3] != ['-s','-'] or len(sys.argv) != 4:
        raise ValueError('Expected a single Linux build tool')
    check(Path(sys.argv[3]))
