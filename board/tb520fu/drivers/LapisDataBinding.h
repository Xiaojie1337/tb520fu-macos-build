// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Upstream-Ref: UniXNU/RamBlock@737f6dae119ef11990e77dc06bcead945098865e
// Included after the pinned SourceRootBinding identity and unique-match helpers.
#pragma once

namespace {
struct LapisDataPath {
  IOService *chain[kProviderLimit] = {};
  unsigned count = 0;
  MediaIdentity identity = {};

  LapisDataPath() = default;
  LapisDataPath(const LapisDataPath &) = delete;
  LapisDataPath &operator=(const LapisDataPath &) = delete;
  ~LapisDataPath() {
    while (count) {
      --count;
      chain[count]->release();
    }
  }

  // Retain every step including the leaf. A borrowed provider pointer is
  // unsafe across the storage attach and read operations, both of which sleep.
  NativeRamBlock *capture(const char *uuid, size_t limit) {
    IOService *leaf = mediaForUUID(uuid);
    if (!leaf) return nullptr;
    chain[count++] = leaf;
    if (!copyIdentity(leaf,identity) || strcmp(identity.uuid,uuid) ||
        strlen(identity.name)+6 > limit) return nullptr;
    for (;;) {
      IOService *current = chain[count-1];
      if (current->isInactive()) return nullptr;
      NativeRamBlock *store = OSDynamicCast(NativeRamBlock,current);
      if (store) return count > 1 ? store : nullptr;
      if (count == kProviderLimit) return nullptr;
      IORegistryEntry *parent = current->copyParentEntry(gIOServicePlane);
      IOService *next = OSDynamicCast(IOService,parent);
      if (!next) { OSSafeReleaseNULL(parent); return nullptr; }
      for (unsigned i=0; i<count; ++i) {
        if (chain[i] == next) { next->release(); return nullptr; }
      }
      chain[count++] = next;
    }
  }

  bool stable() const {
    if (count < 2) return false;
    IOService *number = mediaForDevice(identity.device);
    IOService *uuid = mediaForUUID(identity.uuid);
    const bool unique = number == chain[0] && uuid == chain[0];
    OSSafeReleaseNULL(number);
    OSSafeReleaseNULL(uuid);
    if (!unique) return false;
    for (unsigned i=0; i<count; ++i) {
      if (chain[i]->isInactive()) return false;
      if (i+1 == count) break;
      IORegistryEntry *parent = chain[i]->copyParentEntry(gIOServicePlane);
      const bool unchanged = parent == chain[i+1];
      OSSafeReleaseNULL(parent);
      if (!unchanged) return false;
    }
    MediaIdentity now = {};
    return copyIdentity(chain[0],now) && sameIdentity(identity,now);
  }
};
} // namespace

static int selectVolumeSeed(const char *uuid, dev_t *device, char *path, size_t size,
    uint64_t *seedBase, uint64_t *seedBytes, uint8_t seedDigest[32])
{
  if (device) *device = NODEV;
  if (path && size) path[0] = 0;
  if (seedBase) *seedBase = 0;
  if (seedBytes) *seedBytes = 0;
  if (seedDigest) memset(seedDigest,0,32);
  const bool withSeed = seedBase && seedBytes && seedDigest;
  if (!validUUID(uuid) || strcmp(uuid,kLapisDataUUID) || !device || !path || size < 7 ||
      (!withSeed && (seedBase || seedBytes || seedDigest))) return 0;
  LapisDataPath owner;
  NativeRamBlock *store = owner.capture(uuid,size);
  if (!store || !owner.stable()) return 0;
  store->attachStore();
  uint64_t base=0, bytes=0;
  uint8_t digest[32] = {};
  if (!store->seedInfo(&base,&bytes,digest) || base || !lapis::validSeed(bytes,digest) ||
      !owner.stable()) return 0;
  // No registry pointers are borrowed after the second snapshot. The caller
  // must independently check the mounted device and query the live store again.
  const size_t length = strlen(owner.identity.name);
  memcpy(path,"/dev/",5);
  memcpy(path+5,owner.identity.name,length+1);
  *device = owner.identity.device;
  if (withSeed) {
    *seedBase=base;
    *seedBytes=bytes;
    memcpy(seedDigest,digest,32);
  }
  return 1;
}
