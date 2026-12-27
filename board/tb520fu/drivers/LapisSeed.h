// SPDX-License-Identifier: BSD-2-Clause-Patent
// TB520FU 26C5035r first boot uses the previously validated, accountless
// PackedRAMDisk. This ID is a content check, independent of Apple root trust.
#pragma once
#include <stdint.h>

static constexpr uint64_t kLapisPackedBytes = 23277728;
static constexpr uint64_t kLapisSeedBytes = 3ULL << 30;
static constexpr uint8_t kLapisSeedIdentity[32] = {
    0x45,0x1c,0x7d,0x70,0x59,0x01,0x40,0x44,0x6c,0x43,0x99,0x52,0x7d,0xa2,0x93,0x09,
    0x5c,0xad,0xaa,0xe6,0x46,0x2e,0x8d,0x1c,0xa9,0x18,0x61,0x8e,0xd0,0xa9,0xab,0x98
};

static inline bool lapisValidSeed(uint64_t bytes, const uint8_t *digest)
{
    if (bytes != kLapisSeedBytes || !digest) return false;
    unsigned diff = 0;
    for (unsigned i=0; i<sizeof(kLapisSeedIdentity); ++i)
        diff |= digest[i] ^ kLapisSeedIdentity[i];
    return diff == 0;
}

static inline bool lapisValidSeedWindow(bool packed, bool plain, uint64_t address, uint64_t bytes)
{
    return packed && !plain && address && !(address & 4095) &&
           bytes == kLapisPackedBytes && address <= UINT64_MAX - bytes;
}
