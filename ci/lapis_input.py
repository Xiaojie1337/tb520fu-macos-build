"""Bind the optional TB520FU digitizer to the exact retained 26C5035r IOHIDFamily.
Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
Upstream-Ref: UniXNU/XnuPrelink@440589b0c31625f17edf363e24b3c82c51c70bb9
"""
import hashlib,json,re,struct,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from stage_drivers import UP,sha,check,git

IDENTITY='deb92332f5eeb79b05ace18345debe96adf9f1b570f6c82051c2ff555c6cf3ca'
HOOK=ROOT/'patches/xnu/core/0010-lapis-input.patch'
HOOK_ID='4ada6496b13a30d4b8538be000dba0ea278e3545d85262a734e5dd1d9dc551dd'
PARSER='d71c1e3b2cceffc265a65aa6a076f03d24aebdf31e682f552da49695ecd9a793'
START='_native_tb520fu_input_start'
META='__ZN11IOHIDDevice10gMetaClassE'
FAMILY='com.apple.iokit.IOHIDFamily'
VIRTUAL='__ZTV14LapisDigitizer'
ARCHIVES=['LapisGOP','LapisCDC','LapisStorage','LapisBoard','LapisInput']
BUS_FILES=['LapisInput.cpp','LapisTouch.c','LapisTouch.h','LapisPins.h','LapisBus.h']

def bus_inputs(source_dir=None):
    directory=ROOT/'board/tb520fu/drivers' if source_dir is None else source_dir
    check(directory.resolve(strict=True)==directory and
          all((directory/name).is_file() and not (directory/name).is_symlink() for name in BUS_FILES),
          'Unexpected touch source path')
    return {name:sha(directory/name) for name in BUS_FILES}

def check_transport(path,*,source_dir=None):
    imports=nm(path,['-u','-j'])
    required={'_IOLockSleep','_IOLockWakeup','_native_tb520fu_gop_ready','_lapis_input_notify',
              '_lapis_input_event','_lapis_input_stop','_native_ram_block_gpu_addon','_inflate','_inflateEnd'}
    check('_armcpu_spi_share' not in imports and required<=imports,
          'Unexpected shared IRQ or missing sleep, HID, console or firmware imports')
    return dict(mode='bounded-poll',sources=bus_inputs(source_dir),active_ms=4,idle_ms=8,
                shared_irq=False,checked_imports=sorted(required),object_sha256=sha(path))

def fingerprint(name):
    return hashlib.sha256(name.encode('ascii')).hexdigest()

def spec():
    lock=ROOT/'manifests/lapis-input-abi.lock.json'
    check(sha(lock)==IDENTITY and sha(HOOK)==HOOK_ID and
          sha(ROOT/'board/tb520fu/drivers/LapisAddon.h')==PARSER,'Changed input configuration')
    info=json.loads(lock.read_bytes())
    offsets=info['offsets']
    check(info['target']=='TB520FU_PRC' and info['source']==UP and
          info['profile']=='macos-27.3-26C5035r' and info['family']==FAMILY and
          info['native_base']==info['collection_base']=='0xfffffff007004000' and
          info['meta']==fingerprint(META) and info['meta'] in offsets and
          len(offsets)==len(set(offsets.values()))==76 and
          all(re.fullmatch('[0-9a-f]{64}',k) and 0<v<142655488 and not v%4
              for k,v in offsets.items()),'Unexpected IOHIDFamily profile')
    return info

def prepare(xnu):
    spec()
    path=xnu/'bsd/kern/bsd_init.c'
    check(sha(path)=='49f624b0ad6a789fe4215156f0763358ac93f62ab98e314730d58b5ac00a93a3',
          'Changed pre-input boot sequence')
    for flags in (['--check'],[],['--reverse','--check']):
        git(xnu,'apply',*flags,HOOK)
    check(sha(path)=='a615e67c7d548afe2ce07d1674ca17cfa7e19658421f5ef46fb581bdbace6c94',
          'Unexpected input boot sequence')

def bindings(names):
    info=spec()
    offsets=info['offsets']
    base=int(info['collection_base'],16)
    result={}
    for name in sorted(set(names)):
        key=fingerprint(name)
        if key not in offsets:
            continue
        check(re.fullmatch(r'__Z[A-Za-z0-9_]+',name),'Invalid method spelling')
        result[name]=base+offsets[key]
    check(len(result)==76 and len(set(result.values()))==76 and META in result,
          'Missing retained HID bindings')
    return result

def source(targets):
    text=['.section __TEXT_EXEC,__text,regular,pure_instructions','.p2align 2']
    absolute=[]
    for name,addr in sorted(targets.items()):
        exported=name if name==META else name+'.original'
        absolute.extend([f'.globl {exported}',f'.set {exported}, {addr:#x}'])
        if name!=META:
            text.extend([f'.globl {name}',f'{name}:',' bti c',f' b {exported}'])
    return {'LapisHidCalls':'\n'.join(text)+'\n','LapisHidAddresses':'\n'.join(absolute)+'\n'}

def nm(path,flags):
    return set(subprocess.check_output(['xcrun','nm',*flags,path],text=True,timeout=45).splitlines())

def build(dest,objects,target):
    required=set().union(*(nm(p,['-u','-j']) for p in objects))
    providers=set().union(*(nm(p,['-g','-U','-j']) for p in objects))
    check(not {'_native_touch_firmware','_native_touch_firmware_size'}&required and
          {'_native_ram_block_gpu_addon','_inflate','_inflateEnd'}<=required and START in providers,
          'Wrong input resource transport')
    targets=bindings(required-providers)
    check(not targets.keys() & providers,'Duplicate HID provider')
    return assemble(dest,targets,target)

def assemble(dest,targets,target):
    check(targets==bindings(targets.keys()),"Unverified HID targets")
    outputs=[]
    for stem,asm in source(targets).items():
        path=dest/(stem+'.S')
        out=path.with_suffix('.o')
        path.write_text(asm)
        subprocess.run(['xcrun','clang','-target',target.TRIPLE,'-mkernel','-x','assembler-with-cpp',
                        '-c',path,'-o',out],check=True,timeout=40)
        target.check_object(out.read_bytes(),out.name)
        if sys.platform=='darwin':
            check(struct.unpack_from('<I',out.read_bytes(),8)[0]==0xc0000002,'Wrong kernel arm64e ABI')
        outputs.append(out)
    calls,addresses=outputs
    methods=set(targets)-{META}
    imports={n+'.original' for n in methods}
    check(nm(calls,['-g','-U','-j'])==methods and nm(calls,['-u','-j'])==imports and
          nm(addresses,['-g','-U','-j'])==imports|{META} and not nm(addresses,['-u','-j']),
          'Wrong HID branch or metaclass exports')
    print('TB520FU: compiled 75 HID method adapters and one data reference',flush=True)
    return outputs

def check_link(path):
    defined=nm(path,['-g','-U','-j'])
    matched=bindings(defined)
    check({START,VIRTUAL,META,'__GLOBAL__sub_I_LapisHid.cpp','_native_ram_block_gpu_addon'}<=defined and
          {n+'.original' for n in matched if n!=META}<=defined and
          not {'_native_touch_firmware','_native_touch_firmware_size'}&defined,
          'Native input did not bind to the loader resource interface')
