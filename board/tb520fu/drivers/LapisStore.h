// SPDX-License-Identifier: BSD-2-Clause-Patent
// TB520FU PRC 256 GB, UFS LUN0. Geometry for the explicit 192 GiB install.
#pragma once
#include <stdint.h>

namespace lapis {
constexpr uint64_t block = 4096;
constexpr uint64_t capacity = 60884992;
constexpr uint64_t first = 5972480;
constexpr uint64_t last = capacity - 6;
constexpr uint64_t imageBytes = 17603493888ULL;
constexpr uint64_t seedBytes = 192ULL << 30;
constexpr uint64_t seedPacked = 21762192;
constexpr uint64_t pages = seedBytes / block;
constexpr uint64_t bitmap = (pages + block * 8 - 1) / (block * 8);
constexpr uint64_t window = 1 + bitmap + pages;
constexpr uint64_t reserve = 262144;
constexpr uint64_t store = last + 1 - reserve - window;
constexpr uint64_t guard = 1024;
static_assert(store == 10289658 && bitmap == 1536 && window == 50333185, "UFS store placement");
static_assert(first + imageBytes / block + guard + 18426 == store, "root guard");
constexpr uint8_t identity[32] = {
    0xaf,0x63,0xa5,0x74,0x52,0xa0,0x95,0x5c,0x38,0xdc,0x9d,0x1b,0xc0,0x2c,0xe6,0xb9,
    0x75,0xc7,0x88,0xd7,0x6b,0x1d,0x49,0x25,0x91,0x8b,0x41,0xd1,0xce,0x8c,0xc3,0x48
};

static inline bool validSeed(uint64_t bytes, const uint8_t *digest) {
    if (bytes != seedBytes || !digest) return false;
    unsigned diff = 0;
    for (unsigned i = 0; i != sizeof(identity); ++i) diff |= digest[i] ^ identity[i];
    return !diff;
}

static inline bool validWindow(bool packed, bool plain, uint64_t address, uint64_t bytes) {
    return packed && !plain && address && !(address & (block - 1)) &&
           bytes == seedPacked && address <= UINT64_MAX - bytes;
}

static inline bool validStore(unsigned mode, uint64_t lba, uint64_t length, uint64_t reserved) {
    return mode == 2 && lba == store && length == window && reserved == reserve;
}

template <class Layout> static inline bool validLayout(const Layout &l) {
    return l.gptEntriesLba == 2 && l.gptEntryCount == 32 && !l.manifestStatus &&
           l.userdataFirst == first && l.userdataLast == last && l.imageBytes == imageBytes &&
           l.dataFirst == first && l.dataLast == last && l.dataImageBytes == imageBytes &&
           l.windows == 3 && l.objects == 3;
}
} // namespace lapis
