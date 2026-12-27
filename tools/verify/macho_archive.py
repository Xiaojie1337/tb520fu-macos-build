"""Verify each Darwin ar member and the offsets in the standard ranlib table."""
from pathlib import Path
import hashlib
import struct


def require(cond, why):
    if not cond:
        raise ValueError(why)


def read_members(archive, expected_names):
    require(archive.startswith(b'!<arch>\n'), 'Not a regular archive')
    require(expected_names and len(set(expected_names))==len(expected_names),'Ambiguous object list')
    ptr=8
    table=None
    offsets=[]
    contents={}
    while ptr<len(archive):
        require(ptr%2==0 and ptr+60<=len(archive),'Truncated ar header')
        hdr=archive[ptr:ptr+60]
        require(hdr[58:60]==b'\x60\n' and hdr[48:58].strip().isdigit(),'Malformed ar member')
        size=int(hdr[48:58])
        end=ptr+60+size
        require(0<size and end<=len(archive),'Bad member bounds')
        block=archive[ptr+60:end]
        name=hdr[:16].rstrip()
        if name.startswith(b'#1/'):
            require(name[3:].isdigit() and 0<int(name[3:])<size,'Bad BSD long name')
            n=int(name[3:])
            name,block=block[:n].rstrip(b'\0'),block[n:]
        else:
            name=name.removesuffix(b'/')
        name=name.decode('ascii')
        if name in ('__.SYMDEF','__.SYMDEF SORTED'):
            require(ptr==8 and table is None,'Duplicate or misplaced symbol table')
            table=block
        else:
            require(len(contents)<len(expected_names),'Unlisted archive member '+name)
            expected=expected_names[len(contents)]
            require(expected==name,'Expected '+expected+' but found '+repr(name)[:96])
            require(block[:4]==b'\xcf\xfa\xed\xfe' and len(block)>32,'Missing Mach-O header')
            offsets.append(ptr)
            contents[name]=block
        if size%2:
            require(archive[end:end+1]==b'\n','Missing archive padding')
        ptr=end+size%2
    require(len(contents)==len(expected_names) and ptr==len(archive),'Incomplete driver archive')
    require(table and len(table)>=8,'No Darwin symbol index')
    n=struct.unpack_from('<I',table)[0]
    require(0<n<=len(table)-8 and n%8==0,'Bad symbol index length')
    strings=struct.unpack_from('<I',table,n+4)[0]
    require(0<strings<=len(table)-n-8 and not any(table[n+8+strings:]),'Bad archive string table')
    strings_data=table[n+8:n+8+strings]
    for pos in range(4,n+4,8):
        index,member=struct.unpack_from('<II',table,pos)
        require(member in offsets and index<strings and strings_data.find(b'\0',index)>index,
                'Bad ranlib member reference')
    return contents,n//8


def verify_bytes(archive, objects):
    contents,count=read_members(archive,[p.name for p in objects])
    for p in objects:
        require(contents[p.name]==p.read_bytes(),'Member content mismatch for '+p.name)
    return dict(members=len(contents),symbol_count=count,sha256=hashlib.sha256(archive).hexdigest(),
                size=len(archive),verified_member_names=list(contents),all_bytes_matched=True)


def verify(archive, objects):
    return verify_bytes(Path(archive).read_bytes(),objects)
