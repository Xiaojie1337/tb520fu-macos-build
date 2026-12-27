"""Stage the 256 GB Lapis storage configuration from immutable upstream sources."""
from stage_drivers import BOARD, check, sha, once, pin

RAM = '737f6dae119ef11990e77dc06bcead945098865e'
UPSTREAM = {
    'NativeRamBlock.cpp': '772d47a069c50c9bf92f6c9292668340e005a61d996651033d9af2b6474b897c',
    'PersistOverlay.h': '090b8e97cfc056619ab8621d8f4b5e7e20025753d29f958a42a4cdaf0b832b2d',
    'DirectDisk.h': 'c6c8b18abc2c9db7a247da8178f7d43d4c21e6333cdcb40086734f2419273ff2',
    'SparseDisk.h': '5ab6516488b7daaef88e788fffef17195e7d2f74746da2206c6d9ed3a63c8c74',
    'SeedDisk.h': 'd8a654529b5d56703bcf491c3834b407590995eebcb7a26004448990c200e4a0',
}
HEADERS = {
    'LapisStore.h': '98db0ea8fb334e2e5b67d517b8c516d8c1fa3ce3dcde6d9c55b39a98ec803678',
    'LapisPower.h': 'bc37f905dc370aaa51d6fe98025f4c075f330c1bdd360372f91cb60eb5a9ac32',
    'LapisGpt.h': 'd0543e21584c62f7002709f9f95e37eaae11560189684b9c0068ec4d4398fe29',
}
VOLUME='6DC115A8-9853-477B-B0F0-AE840C9E7961'
SEED_ID='af63a57452a0955c38dc9d1bc02ce6b975c788d76b1d4925918b41d1ce8cc348'
ROOT_HEADER='d93a00b589d64b7e0757aa40288aaa927a5364382ec5a0dd08faa3629d9a7d8b'
PROFILE='TB520FU_PRC-256GB-unixnu-192GiB-v1'
RAM_SOURCE='c80308358edc267bbe780c11480627753a428eeae6e54999d675b7271bcd66b4'
UFS_SOURCE='66cd1ac32f98387a81f597bc8782b04c6790ae882ea304f23989c8f8e04fcfbe'
SYMBOLS={'_native_ufs_store_open','_native_ufs_store_gpt_check','_native_ufs_store_read',
         '_native_ufs_store_write','_native_ufs_store_sync','_native_ram_block_volume_seed',
         '_native_source_root_policies_load','_native_verified_block_volume_device',
         '_native_verified_block_manifest_sha384','_native_data_persist_first_lba'}


def verify_headers():
    check(all(sha(BOARD/name)==digest for name,digest in HEADERS.items()),
          'Persistent board header changed')


def persistent_ufs(code):
    """Use the regular board parser and require both GPTs before enabling the write window."""
    verify_headers()
    code=once(code,'#include "RootDiagnostics.h"',
              '#include "LapisStore.h"\n#include "RootDiagnostics.h"')
    code=once(code,'#include "RootLayout.h"','#include "RootLayout.h"\n#include "LapisGpt.h"')
    code=once(code,'// The Lapis bring-up target only mounts verified, read-only dedicated media.\n'
                   '  // Reject old board overrides, probe modes and persistent or diagnostic writes.',
                   '// Reject any boot argument that could relocate or erase the persistent Data store.')
    code=once(code,'if (probe || rootMode != 1 || storeMode() || logMode() ||',
              '''if (probe || rootMode != 1 || storeMode()!=2 || reserveBlocks()!=lapis::reserve || logMode() ||
      PE_parse_boot_arg_str("data-reset", foreign, sizeof(foreign)) ||
      PE_parse_boot_arg_str("log-reserve", foreign, sizeof(foreign)) ||''')
    code=once(code,'if (storeMode () == 2 && !hostStoreOpen (first, blocks)) reason = "window refused";',
              '''if (!lapis::validStore(storeMode(),first,blocks,reserve) || !firstLba ||
          gStoreGeometry.first!=lapis::first || gStoreGeometry.last!=lapis::last ||
          gStoreGeometry.imageBytes!=lapis::imageBytes) reason = "TB520FU wrong store geometry";
      else if (!hostStoreOpen (first, blocks)) reason = "window refused";''')
    code=once(code,'  if (!gStoreGeometry.valid || !gHost.ready) return 1;', '''  if (!gStoreGeometry.valid || !gHost.ready) return 1;
  static uint8_t pairScratch[4*4096];
  auto read = [](uint64_t lba, uint8_t *dst) {
    return hostRead4k(0,lba,1,dst)==kIOReturnSuccess;
  };
  if (!lapisGptPair(read,pairScratch,gStoreGeometry.headerCrc,gStoreGeometry.entriesCrc)) return 6;''')
    code=once(code,'extern "C" unsigned native_ufs_store_mode (void) { return storeMode (); }',
              '''extern "C" unsigned native_ufs_store_mode (void) { return storeMode (); }
extern "C" unsigned native_ufs_store_gpt_check (void);''')
    code=once(code,'  else if (gStoreRegionBlocks) reason = "already open";',
              '''  else if (gStoreRegionBlocks) reason = "already open";
  else if (native_ufs_store_gpt_check()) reason = "TB520FU changed GPT";''')
    code=once(code,'  native_ufs_root_step = 3;\n  if (layout->manifestStatus != 0) {',
              '''  native_ufs_root_step = 3;
  static constexpr uint8_t expectedHeader[32]={'''+','.join(hex(b) for b in bytes.fromhex(ROOT_HEADER))+'''};
  uint8_t headerDigest[32];
  SHA256_CTX headerHash;
  SHA256_Init(&headerHash);
  SHA256_Update(&headerHash,gScratch,4096);
  SHA256_Final(headerDigest,&headerHash);
  if (layout->manifestStatus != 0 || !lapis::validLayout(*layout) ||
      memcmp(headerDigest,expectedHeader,32)) {''')
    code=once(code,'  gRootObjects = layout->objects;', '''  if (native_ufs_store_gpt_check()) {
    gStoreGeometry.valid=false;
    rootDiagnosticFailure("TB520FU partition mirror mismatch");
    IOFree(layout,sizeof(RootLayout));
    return false;
  }
  gRootObjects = layout->objects;''')
    code=once(code,'#include "LapisStore.h"','#include "LapisStore.h"\n#include "LapisPower.h"')
    code=once(code,'static bool hostBringUp (const char **why)', '''// No HBA access until both mapped GCC domains and all three bus gates qualify.
static __attribute__((noinline)) bool lapisUfsReady(uintptr_t gccPage,uintptr_t phyPage,
                                                   uintptr_t hci,uint32_t &qualifiedCaps,const char **why)
{
  auto gccRead=[=](unsigned offset) -> uint32_t {
    if (offset>=lapis::kPhyRegion) return read32(phyPage,offset-lapis::kPhyRegion);
    return read32(gccPage,offset-lapis::kGccRegion);
  };
  auto hciRead=[=](unsigned offset) -> uint32_t {
    __asm__ volatile("dsb sy" ::: "memory");
    return read32(hci,offset);
  };
  return lapis::qualifyUfs(gccRead,[](unsigned us){ IODelay(us); },hciRead,qualifiedCaps,why);
}

static bool hostBringUp (const char **why)''')
    code=once(code,'  gRootDiagnostic.stage = "controller map";','''  uint32_t qualifiedCaps=0;
  OSSharedPtr<IOMemoryMap> lapisGccMap,lapisPhyMap;
  const uintptr_t gccPage=mapPhys(GCC_BASE+lapis::kGccRegion,4096,lapisGccMap);
  const uintptr_t phyPage=mapPhys(GCC_BASE+lapis::kPhyRegion,4096,lapisPhyMap);
  if (!gccPage || !phyPage) {
    *why="TB520FU GCC power map";
    return false;
  }
  gRootDiagnostic.stage = "controller map";''')
    guard='  if (!lapisUfsReady(gccPage,phyPage,gHost.hc,qualifiedCaps,why)) return false;\n'
    marker='  if (gRootDiagnosticEnabled) {\n    gRootDiagnostic.cap = read32 (gHost.hc, 0x00);'
    code=once(code,marker,guard+marker)
    code=once(code,'    gRootDiagnostic.cap = read32 (gHost.hc, 0x00);','    gRootDiagnostic.cap = qualifiedCaps;')
    code=once(code,'  const bool wide = read32 (gHost.hc, 0) & 0x01000000;',
              '  const bool wide = qualifiedCaps & 0x01000000;')
    code=once(code,'  const unsigned entries = (read32 (gHost.hc, 0) & 0x1f) + 1;',
              '  const unsigned entries = (qualifiedCaps & 0x1f) + 1;')
    marker='  if (!hostStopQueue (why)) return false;'
    code=once(code,marker,guard+marker)
    region=code[code.index('static bool hostBringUp (const char **why)'):code.index(marker)]
    check(region.count(guard)==2 and region.index(guard)<region.index('read32 (gHost.hc,') and
          region.endswith(guard),'UFS handoff check moved')
    return code


def persistent_driver(up,dest):
    verify_headers()
    repo=up/'drivers/RamBlock'
    pin(repo,RAM)
    check(all(sha(repo/k)==v for k,v in UPSTREAM.items()),'Unexpected RamBlock implementation')
    source=repo/'NativeRamBlock.cpp'
    code=once(source.read_text(),'#include "DirectDisk.h"','#include "DirectDisk.h"\n#include "LapisStore.h"')
    code=once(code,'  if(packed && range){map->release();return false;}',
              '  const bool plainInput=range!=nullptr;\n  if(packed && range){map->release();return false;}')
    code=once(code,'  // Boot memory belongs to the loader/kernel;', '''
  if (!lapis::validWindow(packedInput,plainInput,physical,bytes) ||
      !&native_ufs_store_mode || native_ufs_store_mode()!=2 || discardRequested()) return false;
  IORegistryEntry *chosen=IORegistryEntry::fromPath("/chosen",gIODTPlane);
  if (!chosen) return false;
  bool ephemeral=chosen->getProperty("ephemeral-storage")!=nullptr;
  chosen->release();
  if (ephemeral) return false;
  // Boot memory belongs to the loader/kernel;''')
    code=once(code,'    if(logical>0x80000000ULL){',
              '    if(logical!=lapis::seedBytes)return false;\n    if(logical>0x80000000ULL){')
    code=once(code,'      big.bytes=logical;big.capacity=nonzero;',
              '      isBig=true;big.bytes=logical;big.capacity=nonzero;')
    code=once(code,'  // A packed seed was copied page by page',
              '''  if (!isBig || !lapis::validSeed(logical,seedHash) || big.count!=5313) return false;
  // A packed seed was copied page by page''')
    code=once(code,'    if (mode && (sparse.pages || isBig) && &native_ufs_store_open',
              '''    if (mode==2 && isBig && !sparse.pages && !discardRequested() &&
        lapis::validSeed(big.bytes,seedHash) && &native_ufs_store_open''')
    code=once(code,'      if (!native_ufs_store_open(persist::windowBlocks(pages), &first, &why)) {',
              '''      if (native_data_persist_gpt || pages!=lapis::pages ||
          !native_ufs_store_open(persist::windowBlocks(pages), &first, &why) || first!=lapis::store) {''')
    code=once(code,'overlay.open(ops, pages, seedHash, mode == 1, overlayBits, discardRequested())',
              'overlay.open(ops, pages, seedHash, false, overlayBits, false)')
    code=once(code,'        native_data_persist_gpt_after = native_ufs_store_gpt_check();',
              '''        native_data_persist_gpt_after = native_ufs_store_gpt_check();
        if (native_data_persist_gpt_after || result!=persist::Open::Resumed ||
            overlay.generation!=1 || !direct || !stageCount || !overlay.active || overlay.readOnly) {
          direct=false;
          overlay.active=false;
          native_data_persist_state=4;
        }''')
    code=once(code,'    IOLockLock(gate);bool ready=available();',
              '''    IOLockLock(gate);
    bool ready=available() && isBig && storeAttached && direct && overlay.active && !overlay.readOnly &&
        !__atomic_load_n(&directFailed,__ATOMIC_ACQUIRE) && native_data_persist_state==2 &&
        !native_data_persist_gpt && !native_data_persist_gpt_after && native_data_persist_first_lba==lapis::store &&
        capacity*512==lapis::seedBytes && lapis::validSeed(big.bytes,seedHash);''')
    code=once(code,'  if (!uuid || strlen(uuid) != 36 || !device || !path || size < 6) return 0;',
              '  if (!uuid || strlen(uuid) != 36 || strcmp(uuid,"'+VOLUME+'") || !device || !path || size < 6) return 0;')
    staged=dest/source.name
    check(not staged.exists(),'Refusing to replace a staged RamBlock')
    staged.write_text(code)
    return staged


def evidence(ram,ufs):
    verify_headers()
    check(sha(ram)==RAM_SOURCE and sha(ufs)==UFS_SOURCE,'Staged persistent source mismatch')
    return expected()


def expected():
    return dict(profile=PROFILE,driver=RAM_SOURCE,ufs=UFS_SOURCE,headers=HEADERS,upstream=UPSTREAM,
                seed_identity=SEED_ID,volume=VOLUME,root_header=ROOT_HEADER,logical_bytes=192<<30,
                first_lba=10289658,window_blocks=50333185,reserve_blocks=262144,
                reset_allowed=False,hardware_verified=False)


def inspect_binary(path):
    data=path.read_bytes()
    check(b'TB520FU GCC power map\0' in data and b'TB520FU UFS power or clock unavailable\0' in data and
          b'TB520FU UFS incompatible queue state\0' in data and b'lapisUfsReady' in data,
          'Missing SM8650 UFS handoff checks')
    check(VOLUME.encode()+b'\0' in data and b'TB520FU changed GPT\0' in data and
          b'TB520FU partition mirror mismatch\0' in data and b'TB520FU wrong store geometry\0' in data,
          'Expected the production Lapis persistence checks')
    check(all(s.encode()+b'\0' in data for s in SYMBOLS),'Missing persistence symbol')
