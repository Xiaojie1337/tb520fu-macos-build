"""Materialize the Lapis SM8650 port from immutable upstream sources, never a live checkout.

Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
Upstream-Ref: UniXNU/UniXNU@0c1bac3d51a3009dca1708b15a5198f4b43d057a
Board wiring: Lenovo-Yoga-Tab-Plus/linux-lapis@48173af51b28bd9b8b399d4ee8f90d06c0d333ca
"""
from pathlib import Path
import hashlib
import io
import json
import os
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT/'board/tb520fu/drivers'
UP = '0c1bac3d51a3009dca1708b15a5198f4b43d057a'
REF = '4c507c15b5932aa0f6319bbe3704688d684a1dbd'
UFS = '8f7ea0f20edef952a62233275c2e1ac659f281e2'
GENI = 'eac47baefe6a5d2368a70351e6ad1b6361bedbe2'
GOP = 'b0d812d578efa2acb005b66f73168891719af09a'


def check(ok, why):
    if not ok:
        raise ValueError(why)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(path, *args):
    return subprocess.check_output(['git','--no-replace-objects','-C',str(path),*args],timeout=100)


def pin(path, revision):
    check(git(path,'rev-parse','HEAD').decode().strip() == revision, f'Wrong {path.name} revision')


def export(path, revision, dest, *names):
    pin(path, revision)
    data = git(path, 'archive', '--format=tar', revision, '--', *names)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for m in archive:
            check(m.isfile() or m.isdir(), 'Unexpected link '+m.name)
        archive.extractall(dest, filter='data')


def once(s, old, new):
    check(s.count(old)==1, f'Expected unique source anchor: {old[:75]}')
    return s.replace(old,new)


def span(s, start, stop, replacement=''):
    a = s.index(start)
    b = s.index(stop,a+len(start))
    return s[:a]+replacement+s[b:]


def nvt(s):
    # Only import the NT36532 wire, identification and SRAM protocol. Lapis sends
    # contact events and does not expose the TB710FU raw-matrix/HID layout.
    s = span(s, 'int tb710fu_nvt_decode_points(', 'int tb710fu_nvt_set_pen_support(')
    s = s[:s.index('int tb710fu_nvt_decode_pen(')]
    s = span(s, 'int tb710fu_nvt_read_frame(', '/* ---- NT36532 host firmware')
    s = span(s,'static int nvt_engine_reset(', '/* The bootloader exposes')
    s = span(s,'    if (reset_first && nvt_engine_reset(', '    for (attempt = 0;')
    s = once(s,'scratch_bytes < 3u || rx_bytes < 3u)', 'scratch_bytes < 122u || rx_bytes < 122u)')
    s = span(s,'    chip->cascade = 0;', '    chip->identified = 1;', '''    uint8_t casc = 0;
    int rc = tb710fu_nvt_read(chip, TB710FU_NVT_ENB_CASC, &casc, 1u);
    if (rc != TB710FU_NVT_OK) return rc;
    chip->cascade = !(casc & 1u);
    chip->event_buf = TB710FU_NVT_EVENT_BUF;
''')
    s = once(s, 'if (!chip || !info) return', 'if (!chip || !info || event_buf != TB710FU_NVT_EVENT_BUF) return')
    s = once(s,'delay_ms(chip->bus->ctx, 5u);\n    }\n    return TB710FU_NVT_ERR_FW;',
             'delay_ms(chip->bus->ctx, 10u);\n    }\n    return TB710FU_NVT_ERR_FW;')
    s = once(s,'if (!d || size < 0x40u) return TB710FU_NVT_ERR_FW;', '''if (!d || size != 245760u || memcmp(d + size - 3, "NVT", 3) ||
        (unsigned)d[size - 4096] + d[size - 4095] != 255u)
        return TB710FU_NVT_ERR_FW;''')
    s = once(s,'end < 0x30u || end > size', 'end != 0x200u || end > size')
    s = once(s,'p->size == 0u || (uint64_t)p->bin_addr + p->size > size',
             'p->size == 0u || (uint64_t)p->bin_addr + p->size >= size')
    s = once(s,'p->size != 0u && (uint64_t)p->bin_addr + p->size > size',
             '''p->size != 0u && ((uint64_t)p->bin_addr + p->size >= size ||
                              (uint64_t)p->sram_addr + p->size >= TB710FU_NVT_EVENT_BUF)''')
    # A missing golden CRC is a malformed image, never invent a replacement.
    s = span(s,'            /* Stock no-flash packages', '        } else if (i < 2u + info_num)', '''            p->crc = nvt_le32(d, 0x18u + i * 4u);
            if (!p->crc) return TB710FU_NVT_ERR_FW;
''')
    s = span(s, 'static uint32_t nvt_crc32_words(', 'static int nvt_write_sram_bulk(')
    s = span(s, '    const uint32_t primary_buf =', '    memset(&local_diag', '''    const uint32_t primary_buf = TB710FU_NVT_EVENT_BUF;
    if (!chip || !chip->bus || !chip->bus->delay_ms || !image ||
        !chip->identified || chip->event_buf != primary_buf) return TB710FU_NVT_ERR_PARAM;
''')
    s = once(s,'        uint8_t zeros[7] = {0};','        uint8_t zeros[1] = {0};')
    s = once(s,'if ((uint64_t)parts[i].bin_addr + wlen > bytes) wlen = parts[i].size;',
             'if ((uint64_t)parts[i].bin_addr + wlen > bytes) return TB710FU_NVT_ERR_FW;')
    s = once(s,'on both candidate event buffers (neither overlaps SRAM code)', 'only on the Lapis event page')
    s = span(s,'        if (rc == TB710FU_NVT_OK)\n            rc = tb710fu_nvt_write(chip, alt_buf',
             '        if (rc != TB710FU_NVT_OK) { diag->rc = rc; continue; }')
    s = once(s, 'for (i = 0u; i < 40u; ++i)', 'for (i = 0u; i <= 10u; ++i)')
    s = once(s,'            uint8_t b2[5] = {0};\n','')
    s = span(s,'            if (tb710fu_nvt_read(chip, alt_buf','            if (chip->bus->delay_ms)')
    s = span(s,'    rc = tb710fu_nvt_write(chip, chip->event_buf + TB710FU_NVT_EVENT_HOST_CMD',
             '        if (chip->bus->delay_ms) chip->bus->delay_ms(chip->bus->ctx, 20u);',
             '''    for (retry = 0; retry < 5; ++retry) {
        rc = tb710fu_nvt_write(chip, chip->event_buf + TB710FU_NVT_EVENT_HOST_CMD, cmd, sizeof(cmd));
        if (rc != TB710FU_NVT_OK) return rc;
''')
    check('alt_buf' not in s and 'EVENT_BUF_E' not in s and 'wlen = parts[i].size;' not in s, 'NVT board mismatch')
    return s


def nvt_header(s):
    s = span(s,'/* Novatek NT36532', '#ifndef TB710FU_NVT_H',
             '/* NT36532 wire protocol derived from UniXNU/ShengNovatekTouch via TB710FU. */\n')
    s = span(s,'#define TB710FU_NVT_EVENT_BUF_E', '#define TB710FU_NVT_BOOT_RDY')
    s = span(s,'/* ---- frame geometry', '#define TB710FU_NVT_READ_MAX')
    s = span(s,'struct tb710fu_nvt_point {','/* One SPI transaction.')
    s = span(s,'struct tb710fu_nvt_peek {','int tb710fu_nvt_chip_init(')
    s = span(s,'/* Read the chip id', '#define TB710FU_NVT_EVENT_HOST_CMD')
    s = span(s,'#define TB710FU_NVT_PEN_OFFSET', '#define TB710FU_NVT_RESET_STATE_INIT')
    s = span(s,'/* Read the whole raw frame.', 'int tb710fu_nvt_set_pen_support(')
    s = span(s,'int tb710fu_nvt_decode_pen(', '#endif')
    return s


def cpufreq(s):
    s = once(s,'kCpus = 6;', 'kCpus = 8;')
    s = once(s,'// Default matches the 8 GB reference binning [0x000,0x300,0x400,0x500,0x600,0x700].',
             '// Lapis has all eight physical CPUs. Verify every logical ID before MMIO.')
    s = once(s,'gCpuDomain[kCpus] = {0, 3, 3, 1, 1, 2};','gCpuDomain[kCpus] = {0, 0, 3, 3, 3, 1, 1, 2};')
    s = once(s,'unsigned detected = 0;', 'unsigned detected = 0, logical = 0, physical = 0;\n    bool invalid = false;')
    s = once(s,'if (dom >= 0) {','''if (dom < 0 || (mpidr & ~0x700u) || (logical & (1u << cid)) ||
                (physical & (1u << (mpidr >> 8)))) {
                invalid = true;
            } else {
                logical |= 1u << cid;
                physical |= 1u << (mpidr >> 8);''')
    s = once(s,'gCpuDomainsDetected = detected;', 'gCpuDomainsDetected = !invalid && logical == 255 && physical == 255 ? detected : 0;')
    s = once(s,'unsigned mode = 4, capMHz', 'unsigned mode = 0, capMHz')
    s = once(s,'if (!gMode) return;', 'if (!gMode || gCpuDomainsDetected != kCpus) return;')
    s = once(s,'dom=%u,%u,%u,%u,%u,%u(det=', 'dom=%u,%u,%u,%u,%u,%u,%u,%u(det=')
    s = once(s,'gCpuDomain[5], gCpuDomainsDetected);','gCpuDomain[5], gCpuDomain[6], gCpuDomain[7], gCpuDomainsDetected);')
    s = once(s,'dom=%u,%u,%u,%u,%u,%u peer_rise=', 'dom=%u,%u,%u,%u,%u,%u,%u,%u peer_rise=')
    s = once(s,'gCpuDomain[5],\n           __atomic_load_n','gCpuDomain[5], gCpuDomain[6], gCpuDomain[7],\n           __atomic_load_n')
    s = once(s,'tb710fu-cpufreq=<mode>` (default 4)', 'tb710fu-cpufreq=<mode>` (default 0 on Lapis)')
    s = s.replace('tb710fu-cpufreq','tb520fu-cpufreq').replace('TB710FU cpufreq','TB520FU cpufreq')
    return s


def hid(s):
    for a,b in [('0x26u, 0x00u, 0x7Du','0x26u, 0xFFu, 0x72u'),
                ('0x26u, 0x20u, 0x4Eu','0x26u, 0xDFu, 0x47u'),
                ('0x46u, 0xAFu, 0x0Au','0x46u, 0xB4u, 0x0Au')]:
        s = once(s,a,b)
    for a,b in [('32000','29439'), ('20000','18399'), ('2735','2740'), ('273.5 mm','274.0 mm')]:
        s=s.replace(a,b)
    return s


def ufslayout(s):
    # Dedicated GPT name must match in full. Never fall back to an Android partition.
    s = once(s, '  const char *wanted = gRootPartitionName ? gRootPartitionName : "userdata";',
             '''  if (!gRootPartitionName || strcmp(gRootPartitionName, "unixnu") ||
      (gDataPartitionName && strcmp(gDataPartitionName, "unixnu"))) {
    *why = "Lapis requires a dedicated unixnu partition";
    return false;
  }
  const char *wanted = gRootPartitionName;''')
    return s


def source_storage(s):
    s=s.replace('TB710FU SourceStorage','TB520FU SourceStorage')
    # Fail before taking over the UFS controller if the handoff is absent or
    # ambiguous. The RamBlock driver checks exact size, addresses and pages.
    s=once(s,'    TB710FU_SS_STEP("gate-passed");','''    IORegistryEntry *dtMap = IORegistryEntry::fromPath("/chosen/memory-map", gIODTPlane);
    const bool hasSeed = dtMap && dtMap->getProperty("PackedRAMDisk") && !dtMap->getProperty("RAMDisk");
    OSSafeReleaseNULL(dtMap);
    if (!hasSeed) panic("TB520FU SourceStorage: expected only the packed Data seed");
    TB710FU_SS_STEP("gate-passed");''')
    s=span(s,'    // Start the Data seed RAM disk after UFS','        TB710FU_SS_STEP("ramdisk-start-begin");',
           '''    // Only the checked, volatile Data seed is supported on this board.
    {
''')
    return s


def ufs(s):
    s = once(s,'const char *gRootPartitionName = "userdata";','const char *gRootPartitionName = "unixnu";')
    s = span(s,'  static char rootPartition[32];','  native_ufs_probe_requested =', '''  // The Lapis bring-up target only mounts verified, read-only dedicated media.
  // Reject old board overrides, probe modes and persistent or diagnostic writes.
  char foreign[32] = {};
  if (probe || rootMode != 1 || storeMode() || logMode() ||
      PE_parse_boot_arg_str("tb710fu-root-partition", foreign, sizeof(foreign)) ||
      PE_parse_boot_arg_str("tb710fu-data-partition", foreign, sizeof(foreign))) return false;
''')
    return s.replace('manifest in userdata', 'manifest in unixnu').replace('LUN 0 userdata window','LUN 0 unixnu window')


def cdc_platform(s):
    # A boot log transport only. No host commands, no alternate display or
    # power-policy launch and no modification of SMMU stream mappings.
    s = span(s,'// RPMh and PM8550B','// Replay an osfmk',
             '// Lapis requires an existing firmware DMA route. Bulk OUT has no command handler.\n')
    s = span(s,'extern void tb710fu_dump_procs(', 'extern volatile uint32_t armcpu_gic_ready;')
    s = span(s,'static char gRxLine[192];','static const char *gStage;')
    s = span(s,'static void cdc_smmu_write(', 'static void cdc_delay(')
    # Preserve Lapis factory eUSB2 tuning. Do not program the reference tablet's analog settings.
    s = span(s,'                        TB710FU_CDC_REPEATER_ENABLE, 0x80u) ||',
             '        cdc_refuse("spmi-write");','''                        TB710FU_CDC_REPEATER_ENABLE, 0x80u)) {
''')
    s = span(s,'/* Host-to-device commands accepted', '// SM8650 USB30_PRIM block')
    s = span(s,'    // Once the route is open,','    cdc_refuse(cdc_smmu_tag(result));')
    # Lapis publishes the PE console directly. The reference board's display
    # worker and its DPU register survey are unrelated to the log transport.
    s = span(s,'/*\n * Display bring-up thread.', 'static volatile uint32_t gCdcHostYield')
    s = span(s,'    /* weak_import resolves to address 0 when the driver',
             '    cdc_log("TB710FU CDC: bcm flags=')
    s = span(s,'        /* Queue the display thread immediately', '        unsigned previous = 0;')
    s = span(s,'    } else {\n        /* The platform never came up,',
             '    (void)thread_terminate(current_thread());', '    }\n')
    s = span(s,'    /* pl95: arm the post-root settle deadline', '    thread_t worker = THREAD_NULL;')
    s = span(s,'// Answered to the services hook', 'int tb710fu_cdc_owns_display(void)')
    s = s.replace('int tb710fu_cdc_owns_display(void)', 'static int cdc_requested(void)')
    s = once(s,'!tb710fu_cdc_owns_display()', '!cdc_requested()')
    s = span(s,'    /* Lift SM8650 CPU EPSS', '    int enabled = 0;')
    s = span(s,'/* Verbs the panic shell executes.', 'int tb710fu_cdc_panic_drain(')
    s = s[:s.index('// Called from halt_all_cpus()')]
    s = span(s,'        const unsigned cmd = gPendingCmd;', '        cdc_delay(NULL, 500u);')
    s = once(s,'            if (gPendingCmd) cdc_exec_pending_cmd();\n','')
    s = once(s,'configured && !gPendingCmd &&','configured &&')
    s = once(s,'.on_rx = cdc_on_rx','.on_rx = NULL')
    s = s.replace('"TB710FU','"TB520FU').replace('tb710fu-cdc','tb520fu-cdc').replace('tb710fu-gop-settle','tb520fu-gop-settle')
    for forbidden in ('gPendingCmd','cdc_on_rx','_shell_', 'cdc_smmu_write','cdc_set_edl_cookie','cdc_smc4',
                      'tb710fu_a750_start','TB710FU_CDC_REPEATER_TUNE_','native_ufs_dpu_','gDisplay',
                      'cdc_queue_display_thread','native_tb710fu_gop_display_start','tb710fu_cdc_owns_display'):
        check(forbidden not in s, 'Unexpected Lapis CDC code: '+forbidden)
    return s


def gop_platform(s):
    return once(s,'    // The hand-off presenter is attached', '''    if (video.v_baseAddr != 0xd5100000ULL || video.v_width != 2944 ||
        video.v_height != 1840 || video.v_rowBytes != 11776) return false;
    // The hand-off presenter is attached''')


def adapt(path, fn):
    data = fn(path.read_text())
    path.write_text('// Origin-Commit: '+REF+'\n// Target: TB520FU Lapis. Staged by tools/stage_drivers.py.\n'+data)


def stage(dest, ref, ufs_repo, framework, fallback=None, *, persistent=False):
    check(not dest.exists() or not any(dest.iterdir()), 'Select empty stage')
    dest.mkdir(parents=True,exist_ok=True)
    pin(framework,UP)
    pin(ref,REF)
    export(ufs_repo,UFS,dest/'ufs')
    export(framework/'drivers/QcomGeniSpi',GENI,dest/'geni')
    export(framework/'drivers/GopFramebuffer',GOP,dest/'gop')
    paths=['Tb710fuUsbCdc','Tb710fuCpuFreq.cpp','Tb710fuPowerPolicy.h','Tb710fuA750/QcomRpmh.h',
           'SourceStorage.cpp','GopDisplayLayout.h','GopDisplayTiming.h','Tb710fuRpmhXnu.cpp',
           'SourceRootPolicies.cpp','SourceRootBinding.cpp','Tb710fuSourceStorage/RootPolicyBundle.h']
    for stem in ['Tb710fuInput/Tb710fuNvt','Tb710fuInput/Tb710fuHid',
                 'Tb710fuPower/Tb710fuBattmgr','Tb710fuAudio/Tb710fuAcf']:
        paths += [stem+'.h',stem+'.c']
    export(ref,REF,dest,*['package/'+x for x in paths], 'scripts/build-tb710fu-ufs-adapter.py',
           'scripts/build-tb710fu-source-storage.py','upstream.lock.json','scripts/policies/26C5035r')
    patches = {}
    for line in git(ref,'ls-tree','-r',REF,'--','patches/ufs').decode().splitlines():
        mode,kind,blob,name = line.split()
        if Path(name).name[:4] not in ('0013','0014','0015','0016'):
            continue
        data = (fallback/name).read_bytes() if fallback else git(ref,'show',REF+':'+name)
        check(hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==blob,
              'Mismatched patch '+name)
        out = dest/name
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_bytes(data)
        patches[name]=sha(out)
    check(len(patches)==4,'Missing SM8650 UFS patch')
    env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(dest.resolve()))
    for name in patches:
        for args in (['--check'],[]):
            subprocess.run(['git','apply',*args,str((dest/name).resolve())],cwd=dest/'ufs',check=True,env=env)
    pkg=dest/'package'
    touch=pkg/'Tb710fuInput'
    def configured_storage(code):
        result=source_storage(code)
        if persistent:
            return once(result,'Only the checked, volatile Data seed is supported on this board.',
                        'Use the checked APFS seed with the dedicated Lapis store.')
        return result
    adapt(pkg/'SourceStorage.cpp',configured_storage)
    adapt(pkg/'Tb710fuUsbCdc/CdcDwc3.c',lambda s:s.replace('"TB710FU"','"TB520FU"').replace('"TB710FU XNU logs"','"TB520FU XNU logs"'))
    adapt(pkg/'Tb710fuUsbCdc/CdcXnu.c',cdc_platform)
    adapt(dest/'gop/NativeGOPPresenter.cpp',gop_platform)
    adapt(touch/'Tb710fuNvt.c',nvt)
    adapt(touch/'Tb710fuNvt.h',nvt_header)
    adapt(touch/'Tb710fuHid.c',hid)
    adapt(touch/'Tb710fuHid.h',lambda s:span(s,' * Both devices carry',' * Key layout',
        ' * Lapis report 3 is 62 bytes. Ten records carry flags, ID, normalized X/Y\n'
        ' * (0..32767) followed by one contact count at byte 61. Report 4 is the pen.\n'
        ' *\n').replace('3199','2943').replace('1999','1839'))
    adapt(pkg/'Tb710fuCpuFreq.cpp',cpufreq)
    if persistent:
        from stage_store import persistent_ufs
        adapt(dest/'ufs/NativeUfs.cpp',lambda s:persistent_ufs(ufs(s)))
    else:
        adapt(dest/'ufs/NativeUfs.cpp',ufs)
    adapt(dest/'ufs/RootLayout.h',ufslayout)
    adapt(dest/'ufs/tests/RootLayout.cpp',lambda s:once(s.replace('= "userdata";','= "unixnu";')
        .replace('i<8;++i)entries[56+2*i]="userdata"[i]', 'i<6;++i)entries[56+2*i]="unixnu"[i]'),
        '  expect([]{},true,0);','''  expect([]{},true,0);
  expect([]{for(unsigned i=0;i<8;++i) entries[56+2*i]="userdata"[i];},false,0);
  assert(reads==2);
  gRootPartitionName=nullptr;
  expect([]{},false,0); assert(reads==2);
  gRootPartitionName="userdata";
  expect([]{},false,0); assert(reads==2);
  gRootPartitionName="unixnu"; gDataPartitionName="super";
  expect([]{},false,0); assert(reads==2);
  gDataPartitionName=nullptr;'''))
    adapt(dest/'ufs/tests/SmmuTakeover.cpp',lambda s:once(s,'  reset(); auto p=plan();','''  reset();
  auto lapis=[&](uint64_t base,uint64_t bytes){
    return planUfsSmmu(0x60,base,bytes,[&](unsigned at){return r.at(at/4);});
  };
  assert(!lapis(0x980000000ull,0x180000000ull).error);
  assert(!lapis(0xafffff000ull,4096).error);
  for (unsigned shift : {0u,4u,8u}) {
    reset(); r[0x28/4] &= ~(15u<<shift);
    assert(lapis(0x980000000ull,4096).error);
  }
  reset(); auto p=plan();'''))
    return dict(tb710fu=REF,framework=UP,shengufs=UFS,geni=GENI,gop=GOP,patches=patches,
                adapter_sha256=sha(Path(__file__)),
                sources={str(p.relative_to(dest)):sha(p) for p in sorted(dest.rglob('*'))
                         if p.is_file() and p.suffix in ('.h','.c','.cpp','.py')})
