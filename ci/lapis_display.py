"""Build the single-mode TB520FU L1 display from the pinned UniXNU sources.

Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
Upstream-Ref: UniXNU/GopFramebuffer@b0d812d578efa2acb005b66f73168891719af09a
"""
import ast
import importlib.util
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from stage_drivers import BOARD,ROOT,REF,GOP,pin,check,once,sha

INPUTS={
    'scripts/build-tb710fu-gop-display.py':'b9353b87cf231fce404b089856f33a764b9ea976272859ee2788b5c73688d58b',
    'scripts/check-gop-display-abi.py':'b24f769c9ffa2dd056eb3c04adf1fb1742f6e5654e86b8dcac3db1018255f33a',
    'scripts/legacy-display-26C5035r.json':'b599faa9edcecfba11dfde53c934a0eaef70ee22afe8273f5f138d0b58df5b52',
    'package/GopDisplayStart.cpp':'780f4914b91fea5a3ee1e8edd09df685a9238be885876834990ab33508c40c95',
    'package/GopDisplaySupport.cpp':'8dab3a6470caeb94014788f2a3d8c40e99be4ea8c9c9221f43ffd5424a5ff3f8',
    'package/GopDisplayLayout.h':'6fd44ba0006997f3f5ed8ce2e6e08afbb5dee7fb6c851145a2820dc404afbd8c',
    'NativeLegacyDisplay.cpp':'465f5ebfe1df7228c66ecebd2b17a9971a7af64882efd132a907b1b0abacb78a',
    'NativeLegacyRequest.h':'81e89e1f40f2f1d0919567f53bc0564c650488843082693d00b9ea256cafae21',
    'NativeHalfCodes.h':'a7271b437deb79b1c5e2fc59e6d06a70ba07edca7155ba408222de978c48dcef',
}
BOARD_FILES=('LapisDisplay.h','LapisDisplayCopy.inc','LapisDisplayStart.inc',
             'LapisDisplaySupport.inc','LapisBoard.h','LapisConsole.cpp')
LOCK_SHA='f90650e8991abc8d56235e2380d907764f99781d65ac14222dbb3fda2dc80178'
OBJECTS=('NativeLegacyDisplay.cpp','GopDisplayTraits.cpp','LapisDisplayStart.cpp','LapisDisplaySupport.cpp')
CTOR='__GLOBAL__sub_I_NativeLegacyDisplay.cpp'
EXPORTS=('__ZTV19NativeLegacyDisplay','__ZN19NativeLegacyDisplay10gMetaClassE',CTOR,
         '_native_tb520fu_queue_display','_native_legacy_display_allocate',
         '_native_legacy_gop_mapping_observed','_native_legacy_surface_base_offset',
         '_native_legacy_parent_start','_native_legacy_parent_complete_current_swap',
         '_native_legacy_ioav_timing','_native_legacy_ioav_color','_native_legacy_vsync_notify',
         '_native_legacy_parent_swap_submit','_native_legacy_relbufinfo_notify_dispatch',
         '_native_legacy_transfer_observed','_native_legacy_retirement_observed')
PREAMBLE='// SPDX-License-Identifier: BSD-2-Clause-Patent\n// Origin-Commit: '+REF+'\n'


def module(path):
    spec=importlib.util.spec_from_file_location(path.stem,path)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def excerpts(path):
    # The input digest is checked before selecting any of these exact spans.
    lines=path.read_text().splitlines(True)
    def extract(*ranges):
        parts=[]
        for item in ranges:
            if isinstance(item,str):
                parts.append(item+'\n')
            else:
                a,b=(item,item) if isinstance(item,int) else item
                check(1<=a<=b<=len(lines),'Unexpected source extent')
                parts.extend(lines[a-1:b])
        return ''.join(parts)
    return extract


def parent_code(generator):
    # Reuse the reference metaclass, live-family call routing and forwarders.
    # Do not run the 710's panel, backlight or direct-scanout transformations.
    routine=next(f for f in ast.parse(generator.read_text()).body
                 if isinstance(f,ast.FunctionDef) and f.name=='transform_display')
    fields={v.targets[0].id:ast.literal_eval(v.value) for v in routine.body if isinstance(v,ast.Assign)
            and isinstance(v.targets[0],ast.Name) and v.targets[0].id in ('binding','forwarders')}
    pairs,=[ast.literal_eval(v.iter) for v in routine.body if isinstance(v,ast.For) and
            isinstance(v.iter,ast.Tuple) and v.lineno<398]
    check(len(fields)==2 and len(pairs)==7,'Family binding changed')
    return fields['binding'],fields['forwarders'],pairs


def display(source,generator):
    pick=excerpts(source)
    binding,methods,pairs=parent_code(generator)
    # Preserve the UniXNU CPU transfer, power, single-layer validation, and
    # ownership rules. Remove the optional Adreno, diagnostic and DPU sections.
    code=PREAMBLE+pick(
        3,(7,31),(33,39),42,46,48,
        '#include "LapisDisplay.h"\nextern "C" uint64_t native_legacy_surface_base_offset(OSObject *);',
        (106,186),(190,192),(194,196),(200,205),
        '    void removeValidated(const OriginalLegacySwapRequest *r) {for(auto &v:validated)if(v==r)v=nullptr;}',
        (276,281),(437,480),(490,492),
        '        transferred=false;for(auto &entry:validated)entry=nullptr;',
        (498,511),'        startVsync();return true;',(513,524),
        '''        if((!bootMapping && !startHardware()) || !primary || !bootMapping ||
           !getProperty("NativeDisplayEDID") || !getProperty("DisplayAttributes")) {
            native_legacy_parent_stop(this,provider);
            return false;
        }
        if(!native_legacy_set_refresh_properties(this))
            IOLog("TB520FU: cannot publish display refresh\\n");''',
        (530,531),(533,562),(567,597),(599,601),
        '#include "LapisDisplayCopy.inc"',
        (792,798),800,
        '        lastCopyAbs=mach_absolute_time();lastCopyContinuous=mach_continuous_time();',
        801,'        lastCopyContinuous=0;lastCopyAbs=0;',
        (802,815),820,
        '        for(auto &entry:validated)entry=nullptr;\n        transferred=false;',
        (826,850),
        '''        if(swapID && lastCopyAbs)
            (void)native_legacy_relbufinfo_notify_dispatch(this,swapID,lastCopyAbs,lastCopyAbs);''',
        (851,852),
        '''        if(lastCopyContinuous)info.words[0]=lastCopyContinuous;
        else memcpy(&info.words[0],self+kLegacySwapInfoTime,8);''',
        (854,856),
        '''        if(held) {
            const unsigned next=(swapInfoWrite+1)%kSwapInfoRing;
            if(next==swapInfoRead)swapInfoRead=(swapInfoRead+1)%kSwapInfoRing;
            swapInfoWrite=next;
            return kIOReturnSuccess;
        }''',
        (858,890),
        '''    IOReturn setFrameInfoNotificationState(void *request,bool enable) override {
        if(!request)return kIOReturnBadArgument;
        if(!enable) {
            auto p=static_cast<unsigned char *>(request);
            bzero(p+kNotifyMask,4);bzero(p+kNotifyLastTime,8);
        }
        return kIOReturnSuccess;
    }
    IOReturn notifyCrcReady(uint32_t) override {return kIOReturnUnsupported;}''',
        (893,926),
        '''                    Plane plane={};
                    if(readPlane(surface,width,height,plane)){accepted=true;reason=0;}''',
        (944,956),
        '''        if(accepted && !lapisEnqueue(validated,request)){accepted=false;reason=6;}
        if(!accepted)removeValidated(request);''',
        (966,1015),
        '''                if(valid)valid=publishDisplayAttributes(width,height);
                if(valid)valid=publishDisplayContainer(width,height);''',
        (1018,1172),
        '''            if(strcmp(text,LAPIS_DISPLAY_CONTAINER) ||
               !lapisDisplayEDID(edid,sizeof(edid),u) ||
               !setProperty("IOMFBUUID",text))return false;''',
        (1174,1175),
        '''        if(!data)return false;
        const bool stored=setProperty("NativeDisplayEDID",data);
        data->release();
        return stored;
    }
    bool attachDisplayObject() {
        const OSReturn loaded=OSKextLoadKextWithIdentifier("com.apple.iokit.IOGraphicsFamily");
        OSObject *object=OSMetaClass::allocClassWithName("IODisplay");
        if(!object)object=OSMetaClass::allocClassWithName("IODisplayConnect");''',
        (1189,1201),'        return attached;\n    }',(1205,1214),
        '''    IOReturn setDisplayDevice(uint32_t device) override {
        if(!primary || !bootMapping)return kIOReturnNotReady;
        return setProperty("DisplayDevice",device,32)?kIOReturnSuccess:kIOReturnNoMemory;
    }
    IOReturn setGammaTable(void *) override {return kIOReturnUnsupported;}''',
        (1218,1219),'    IOReturn swapSetColorMatrix(void *,uint32_t,uint32_t) override {return kIOReturnUnsupported;}',
        1222,methods,(1223,1226),binding,
        '''IOService *native_legacy_display_allocate(void) {
    auto display=new NativeLegacyDisplay;
    if(display)native_tb710fu_gop_adopt(display);
    return display;
}''')
    for old,new in pairs:
        check(old in code,'Missing base call '+old)
        code=code.replace(old,new)
    code=once(code,'if(hz<=60 || hz>240)return true;', 'if(hz!=LAPIS_DISPLAY_HZ)return false;')
    code=once(code,'        publishOneLayer();','''        publishOneLayer();
        startVsync();
        if(!vsyncTimer || !getProperty("IOMFBNumLayers") || !attachDisplayObject()) {
            stop(provider);
            return false;
        }''')
    code=once(code,'        startVsync();return true;','        return true;')
    code=once(code,'void announcePoweredByFirmware()', 'bool announcePoweredByFirmware()')
    code=once(code,'applyStateRequest(&request,false);','return applyStateRequest(&request,false)==0;')
    code=once(code,'if(primary && bootMapping)announcePoweredByFirmware();',
              'if(!announcePoweredByFirmware()){native_legacy_parent_stop(this,provider);return false;}')
    code=once(code,'    void stop(IOService *provider) override {',
              '''    IOService *connector=nullptr;
    void stop(IOService *provider) override {
        if(connector){connector->detach(this);OSSafeReleaseNULL(connector);}
        if(consoleReleased){PE_initialize_console(nullptr,kPEEnableScreen);consoleReleased=false;}''')
    code=once(code,'void publishDisplayContainer','bool publishDisplayContainer')
    code=once(code,'self->getProperty("NativeDisplayEDID")','getProperty("NativeDisplayEDID")')
    code=once(code,'attached=display->attach(self);','''attached=display->getProperty("IODisplayEDID") &&
                     display->getProperty("DisplayProductID") &&
                     display->getProperty("DisplayVendorID") && display->attach(this);
            if(attached){display->retain();connector=display;}''')
    code=once(code,'if(display && edid && display->init())',
              'if(display && edid && edid->getLength()==LAPIS_EDID_SIZE && display->init())')
    code=once(code,'if(type!=3)return','if(!request || type!=3)return')
    code=once(code,'auto r=static_cast<unsigned char *>(request);',
              'if(!request || !blob)return kIOReturnBadArgument;\n        auto r=static_cast<unsigned char *>(request);')
    code=once(code,'word==1?info->words[0]-last:', 'word==1?((last && info->words[0]>=last)?info->words[0]-last:0):')
    code=once(code,'memcpy(r+kNotifyLastTime,&info->words[0],8);',
              'if(info->words[0])memcpy(r+kNotifyLastTime,&info->words[0],8);')
    code=once(code,'if(clock>0xffff)clock=0xffff;', 'if(clock>0xffff)return false;')
    code=code.replace('width*254ULL/pitch/10','(width*254ULL+5*pitch)/(10*pitch)')
    code=code.replace('height*254ULL/pitch/10','(height*254ULL+5*pitch)/(10*pitch)')
    code=once(code,'"SupportsStandby",kOSBooleanTrue','"SupportsStandby",kOSBooleanFalse')
    code=once(code,'putNumber(product,"ProductID",0)','putNumber(product,"ProductID",1)')
    code=once(code,'if(!provider || PE_current_console(&video) || !video.v_baseAddr ||',
              'if(!provider || PE_current_console(&video) || video.v_baseAddr!=LAPIS_GOP_BASE || video.v_display!=1 ||')
    return code


def verify_receipt(receipt):
    lock=ROOT/'manifests/lapis-display.lock.json'
    check(sha(lock)==LOCK_SHA,'Wrong display lock')
    wanted=json.loads(lock.read_bytes())
    check(wanted['target']=='TB520FU_PRC' and wanted['sources']==INPUTS and
          wanted['profile']=={k:v for k,v in receipt.items() if k!='late'} and
          receipt['files']=={name:sha(BOARD/name) for name in BOARD_FILES},
          'Different CPU display ABI, inputs or generated sources')


def support(source):
    pick=excerpts(source)
    # Reuse the 26C5035r IOSurface accessors and IOAV factory / event senders.
    # Plane-table stride takes precedence when present. Missing layouts fail.
    code=PREAMBLE+pick((16,18),(21,23),(25,26),(33,41),(47,50),(55,65),68,
        (242,251),(285,435),(494,521),(537,541),543,
        '''            return planeStride;
        }
        return 0;
    }
    return stride;
}''',
        (573,587),(594,602),(2125,2359),'#include "LapisDisplaySupport.inc"')
    return code.replace('TB710FU GopDisplay:', 'TB520FU GopDisplay:')


def start(source):
    pick=excerpts(source)
    # Retain the original metaclass check, six base virtuals and every family
    # forwarder. Allocate the dedicated range only once in LapisConsole.
    code=PREAMBLE+pick((20,40),(129,347),(529,567),
        'static bool lapisBindFramebuffer() {',pick((582,652)).replace('return;','return false;'),
        '    return true;\n}', '#include "LapisDisplayStart.inc"')
    code=code.replace('TB710FU GopDisplay:', 'TB520FU GopDisplay:')
    return code


def stage(ref,gop,out):
    pin(ref,REF)
    gen=ref/'scripts/build-tb710fu-gop-display.py'
    for name,digest in INPUTS.items():
        file=(ref if '/' in name else gop)/name
        check(not file.is_symlink() and sha(file)==digest,'Wrong display source '+name)
    builder=module(gen)
    abi=json.loads((ref/'scripts'/builder.FIXTURE).read_bytes())
    lock=json.loads((ref/'upstream.lock.json').read_bytes())
    check(abi['kernelcache_sha256']==lock['kernelcache_sha256'],'Wrong 26C5035r kernel')
    module(ref/'scripts/check-gop-display-abi.py').check_fixture(abi)
    out.mkdir(exist_ok=True,parents=True)
    builder.generate_abi_header(out/'OriginalLegacyFramebufferABI.h',abi)
    for name,body in [(OBJECTS[0],display(gop/OBJECTS[0],gen)),
                      (OBJECTS[2],start(ref/'package/GopDisplayStart.cpp')),
                      (OBJECTS[3],support(ref/'package/GopDisplaySupport.cpp'))]:
        for forbidden in ('native_ufs_dpu_', 'tb710fu_panel_', 'native_adreno_', 'tb710fu_backlight',
                          'tb710fu_gop_blank_now','native_legacy_gpu_', 'native_gpu_trace_', 'startDirect('):
            check(forbidden not in body,'Non-CPU display path '+forbidden)
        (out/name).write_text(body)
    return builder,abi


def audit(builder,abi,late,out):
    # Audit the object compiled here, including slot order and every method
    # label. The four XnuPrelink changes apply to the live family only.
    data=late.read_bytes()
    sections,symbols=builder.object_layout(data)
    entries=builder.object_vtable(data,sections,symbols,EXPORTS[0],len(abi['slots']))
    check(len(entries)==483 and all(entries) and abi['base_slots']==272,'Invalid display vtable')
    wanted={s:abi['names'].get(k,[k])[0] for k,s in abi['methods'].items()}
    owned=[]
    bases={}
    for i,(symbol,disc) in enumerate(entries):
        label=builder.demangled_label(symbol)
        if i<abi['base_slots']:
            if label not in builder.IOSERVICE_SLOTS:
                continue
            check(label not in bases,'Duplicate base slot '+label)
            bases[label]=i
        elif i in wanted:
            check(label==wanted[i],'Wrong override for slot '+str(i))
            owned.append(i)
        check(disc and disc==int(abi['slots'][i][1],16),'Compiled method ABI mismatch '+str(i))
    check(set(bases)==set(builder.IOSERVICE_SLOTS) and len(owned)==len(wanted)==28 and
          set(builder.REBOUND_SLOTS)<=set(owned),'Incomplete display virtual methods')
    builder.generate_traits(out/'GopDisplayTraits.h',abi,owned,bases)
    return dict(profile='lapis-efi-cpu-60',source=GOP,reference=REF,
                files={n:sha(BOARD/n) for n in BOARD_FILES},
                generated={n:sha(out/n) for n in (*OBJECTS,'GopDisplayTraits.h','OriginalLegacyFramebufferABI.h')},
                owned=owned,base=bases,slots=len(entries),late=sha(late),hardware_verified=False)


def check_archive(defined,undefined):
    check(set(EXPORTS)<=defined,'Missing display exports '+str(set(EXPORTS)-defined))
    for name in undefined-defined:
        check(not any(s in name for s in ('IOMobileFramebuffer','IOAV','_native_legacy_',
              '_native_tb710fu_','_native_tb520fu_queue_', '_native_adreno_', '_native_ufs_dpu_',
              '_tb710fu_backlight_','_tb710fu_panel_')),'Unresolved display entry '+name)


def check_link(symbols):
    check(all(symbols.count(n)==1 for n in EXPORTS),'Incomplete linked GOP display')
