"""Inspect file-backed Mach-O nlist entries, call sites and referenced volume pins."""
from bisect import bisect_right
from hashlib import sha256
import struct
from lapis_kpi import check

# Expected ordered subsequences. Repeated calls correspond to real, distinct sites.
PREP='_lapis_prepare_volumes'
RES='_lapis_resolve'
CONF='_lapis_confirm'
APFS='_lapis_mount_apfs'
INIT='_load_init_program'
ENT='_IOCurrentTaskHasEntitlement'
RULES={
    '_bsd_init':['_native_source_storage_start','_vfs_mountroot'],
    '_bsdinit_task':[INIT],
    INIT:['_mach_vm_allocate_kernel',PREP,'_load_init_program_at_path'],
    PREP:[RES,CONF,APFS,APFS,'_lapis_link_data','_lapis_firmlink','_lapis_firmlink',
          '_lapis_preboot',APFS,'_lapis_lookup_file',CONF,CONF,CONF,CONF,'_lapis_lookup_file'],
    RES:['_native_ram_block_volume_seed','_native_verified_block_volume_device',
         '_native_verified_block_root_authorized','_native_verified_block_manifest_sha384'],
    CONF:['_vfs_devvp','_vnode_specrdev',RES],
    APFS:['_mount','_vnode_lookup',CONF],
    '_lapis_link_data':['_vn_rdwr','_SHA256_Final','_memcmp','_lapis_firmlink'],
    '_lapis_firmlink':['_vnode_setasfirmlink','_vnode_getfirmlink'],
    '_lapis_preboot':['_lapis_data_dir','_lapis_bind','_lapis_bind','_lapis_bind'],
    '_lapis_bind':['_mount','_vnode_lookup'],
    '_mount':['___mac_mount'],
    '___mac_mount':['_mount_common'],
    '_bindfs_mount':[ENT],
}
PINS={'_lapis_seed_id':(RES,32),'_lapis_envelope':(RES,144),
      '_lapis_volume_uuid':(RES,32),'_lapis_firmlink_id':('_lapis_link_data',32)}

def sx(v,bits):
    return v-(1<<bits) if v&(1<<(bits-1)) else v

def resolver_paths(code,offset,calls,guarded):
    """Audit both reachable arms. The compiler may interleave their basic blocks."""
    seed,*system=RULES[RES]
    data=(('_native_ufs_store_gpt_check',seed) if guarded else (seed,))
    system=tuple(system)
    chains=(data,system)
    expected=set(data+system)
    sites={}
    for child,pos in calls:
        if child not in expected:
            continue
        i,misaligned=divmod(pos-offset,4)
        check(not misaligned and 0<=i<len(code) and code[i]>>26==0x25 and i not in sites,
              'Expected a direct resolver call '+child)
        sites[i]=child
    check(len(sites)==len(expected) and set(sites.values())==expected,
          'Missing or duplicate resolver checks '+str(list(sites.values())))
    # Reject a skipped prerequisite or a transition between arms, even if all
    # the right BL instructions are present in linear file order.
    permitted={chain[:n] for chain in chains for n in range(len(chain)+1)}
    seen=set()
    pending=[(0,())]
    returned=set()
    while pending:
        i,path=pending.pop()
        if (i,path) in seen:
            continue
        check(0<=i<len(code),'Resolver branch outside function')
        seen.add((i,path))
        word=code[i]
        if i in sites:
            path=path+(sites[i],)
            check(path in permitted,'Invalid resolver execution path '+str(path))
        if word&0xfffffc1f==0xd65f0000 or word in (0xd65f0bff,0xd65f0fff):
            returned.add(path)
            continue
        if word&0xffe0001f==0xd4200000:  # BRK is terminal.
            continue
        check(word&0xfe000000!=0xd6000000,'Unexpected indirect resolver branch')
        if word>>26==5:  # B, but not BL
            pending.append((i+sx(word&0x3ffffff,26),path))
            continue
        if word>>24==0x54 or word&0x7e000000==0x34000000:  # B.cond or CBZ/CBNZ
            pending.append((i+sx((word>>5)&0x7ffff,19),path))
        elif word&0x7e000000==0x36000000:  # TBZ/TBNZ
            pending.append((i+sx((word>>5)&0x3fff,14),path))
        # A final call to a noreturn handler has no in-function successor.
        if i+1==len(code) and word>>26==0x25 and i not in sites:
            continue
        pending.append((i+1,path))
    for chain in chains:
        for n in range(1,len(chain)+1):
            check(chain[:n] in returned,'Unreachable resolver result '+str(chain[:n]))
    return dict(data=list(data),system=list(system),return_prefixes=len(returned))

def scan(data,binding,*,guarded=False):
    rules=dict(RULES)
    if guarded:
        rules[PREP]=[ENT,*rules[PREP]]
        rules[RES]=['_native_ufs_store_gpt_check',*rules[RES]]
    wanted={k.encode():k for k in set(rules).union(*rules.values(),PINS)}
    end=len(data)
    check(end>=32,'Truncated Mach-O header')
    magic,cpu,sub,kind,n,sz=struct.unpack_from('<6I',data)
    check((magic,cpu,sub,kind)==(0xfeedfacf,0x100000c,0xc0000002,2)
          and 0<n<=1024 and n*8<=sz<=end-32,'Expected a versioned arm64e kernel')
    sections=[None]
    table=base=None
    off=32
    for _ in range(n):
        check(off+8<=32+sz,'Truncated load command')
        cmd,size=struct.unpack_from('<II',data,off)
        check(size>=8 and not size%8 and off+size<=32+sz,'Invalid load command size')
        if cmd==0x19:
            check(size>=72,'Truncated segment')
            name,vm,mem,fp,span,_,prot,ns=struct.unpack_from('<16s4Q3I',data,off+8)
            name=name.rstrip(b'\0')
            check(size==72+80*ns and fp+span<=end,'Segment bounds')
            if name==b'__TEXT':
                check(base is None and fp==0,'Ambiguous image base')
                base=vm
            for j in range(ns):
                sec,seg,va,l,pos=struct.unpack_from('<16s16sQQI',data,off+72+j*80)
                check(seg.rstrip(b'\0')==name and vm<=va<=va+l<=vm+mem,'Section VM bounds')
                backed=pos==fp+va-vm and pos+l<=fp+span
                sections.append((name,sec.rstrip(b'\0'),va,va+l,pos,backed,prot))
        if cmd==2:
            check(size==24 and table is None,'Invalid nlist command')
            table=struct.unpack_from('<4I',data,off+8)
        off+=size
    check(off==32+sz and table and base,'Missing kernel metadata')
    syms,count,strings,ns=table
    check(32+sz<=syms<syms+16*count<=strings<strings+ns<=end,'Symbol bounds')
    defs={}
    addresses=[]
    for k,typ,idx,_,va in struct.iter_unpack('<IBBHQ',memoryview(data)[syms:syms+count*16]):
        if typ&0xe0 or typ&14!=14 or not k:
            continue
        check(k<ns and 0<idx<len(sections),'Invalid nlist reference')
        seg,sec,lo,hi,pos,backed,prot=sections[idx]
        if (seg,sec)==(b'__TEXT_EXEC',b'__text') and lo<=va<hi:
            addresses.append(va)
        start=strings+k
        if data[start]!=95:
            continue
        stop=data.find(b'\0',start,min(strings+ns,start+96))
        key=wanted.get(bytes(data[start:stop])) if stop>start else None
        if not key:
            continue
        check(key not in defs and backed and lo<=va<hi,'Invalid definition '+key)
        if key in PINS:
            expected=b'__DATA_CONST' if key=='_lapis_volume_uuid' else b'__TEXT'
            check((seg,sec)==(expected,b'__const'),'Invalid constant section '+key)
        else:
            check((seg,sec)==(b'__TEXT_EXEC',b'__text') and prot&4 and not va%4,'Invalid text '+key)
        defs[key]=(va,pos+va-lo,hi)
    check(set(defs)==set(wanted.values()),'Missing definitions '+str(set(wanted.values())-set(defs)))
    targets={va:key for key,(va,_,_) in defs.items()}
    check(len(targets)==len(defs),'Aliased kernel methods or pins')
    addresses.sort()
    sites={}
    references={}
    for parent,required in rules.items():
        addr,offset,limit=defs[parent]
        i=bisect_right(addresses,addr)
        stop=min(limit,addresses[i]) if i<len(addresses) else limit
        check(0<stop-addr<=65536 and (stop-addr)%4==0,'Invalid function range '+parent)
        code=struct.unpack_from('<%dI'%((stop-addr)//4),data,offset)
        calls=[]
        for i,word in enumerate(code):
            pc=addr+i*4
            if word&0x7c000000==0x14000000:
                target=pc+4*sx(word&0x3ffffff,26)
                if target in targets:
                    calls.append((targets[target],offset+i*4))
            if word&0x9f000000==0x90000000 and i+1<len(code):
                nxt=code[i+1]
                if nxt&0xffc00000!=0x91000000 or (nxt>>5)&31!=word&31:
                    continue
                pages=sx(((word>>5)&0x7ffff)<<2|((word>>29)&3),21)
                target=(pc&~4095)+pages*4096+((nxt>>10)&4095)
                key=targets.get(target)
                if key in PINS and PINS[key][0]==parent:
                    references[key]=offset+i*4
        ordered=[t for t,_ in calls]
        cursor=0
        if parent==RES:
            paths=resolver_paths(code,offset,calls,guarded)
        else:
            for child in required:
                check(child in ordered[cursor:],'Missing or misplaced call '+parent+' -> '+child+' '+str(ordered))
                cursor=ordered.index(child,cursor)+1
        if parent==INIT:
            check(ordered.count(PREP)==1 and ordered.index(PREP)<ordered.index('_load_init_program_at_path'),
                  'Initial exec before volume checks')
        if parent==PREP and guarded:
            check(ordered.index(ENT)<ordered.index(RES),'Late entitlement check')
        sites[parent]=[(t,p) for t,p in calls if t in required]
    check(references.keys()==PINS.keys(),'Volume pins not referenced from the expected methods')
    constants={}
    for name,(_,length) in PINS.items():
        va,pos,limit=defs[name]
        check(va+length<=limit,'Truncated constant')
        constants[name]=bytes(data[pos:pos+length])
    check(sha256(constants['_lapis_envelope']).hexdigest()==binding['envelopes_sha256']
          and constants['_lapis_seed_id'].hex()==binding['seed']
          and constants['_lapis_firmlink_id'].hex()==binding['firmlinks'],'Invalid embedded pin')
    for i,(ptr,) in enumerate(struct.iter_unpack('<Q',constants['_lapis_volume_uuid'])):
        check(not (ptr&((3<<62)|(((1<<21)-1)<<30))),'Unexpected UUID pointer encoding')
        va=base+(ptr&0x3fffffff)
        raw=binding['uuids'][i].encode('ascii')+b'\0'
        origins=[pos+va-lo for seg,sec,lo,hi,pos,ok,_ in sections[1:] if ok
                 and (seg,sec)==(b'__TEXT',b'__cstring') and lo<=va and va+len(raw)<=hi]
        check(len(origins)==1 and data[origins[0]:origins[0]+len(raw)]==raw,'Wrong volume UUID '+str(i))
    return dict(calls=sites,references=references,pins={k:defs[k][1] for k in PINS},resolver_paths=paths,
                preflight_entitlement=guarded,live_gpt_recheck=guarded,hardware_verified=False)
