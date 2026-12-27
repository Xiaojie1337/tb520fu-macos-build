// SPDX-License-Identifier: BSD-2-Clause-Patent
// Lapis uses a packed, volatile 3 GiB installer. The genuine upstream seed
// hash is computed before we transfer its pages to the native sparse writer.
// Origin: UniXNU/RamBlock@737f6dae119ef11990e77dc06bcead945098865e
#pragma once
#include "SeedDisk.h"

static constexpr uint64_t kLapisLogical = 3ULL << 30;
static constexpr uint64_t kLapisPages = kLapisLogical / 4096;

// On failure the caller retains sole ownership of every allocation.
// Allocate only the table here. Pages move intact and remain individually
// owned by RamSparseDisk, whose normal free path handles later writes too.
template <class Allocator>
static bool lapisTakeVolatile(SeedDisk &source, RamSparseDisk &dest,
                              uint32_t ephemeral, unsigned store, Allocator &ops) {
    if (ephemeral != 1 || store || dest.pages || dest.resident ||
        source.bytes != kLapisLogical || dest.bytes != source.bytes ||
        !source.page || !source.index || !source.count ||
        source.count != source.capacity || source.count > kLapisPages ||
        source.resident != source.count * 4096) return false;
    for (uint64_t i=0; i<source.count; ++i) {
        if (!source.page[i] || source.index[i] >= kLapisPages ||
            (i && source.index[i] <= source.index[i-1])) return false;
    }
    uint8_t **table=ops.allocateZeroedTable(kLapisPages);
    if (!table) return false;
    for (uint64_t i=0; i<source.count; ++i)
        table[source.index[i]]=source.page[i];
    dest.pages=table;
    dest.resident=source.resident;
    ops.releaseTables(source.index,source.page,source.capacity);
    source={};
    return true;
}
