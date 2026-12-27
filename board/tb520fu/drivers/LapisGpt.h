// SPDX-License-Identifier: BSD-2-Clause-Patent
// Include after the production RootLayout.h. This second check is mandatory
// before accepting persistence. No per-device identifiers in public sources.
#pragma once

template <class Read>
static bool lapisGptPair(Read readBlock, uint8_t *scratch, uint32_t expectedHeader, uint32_t expectedEntries)
{
    auto primary = scratch;
    auto mirror = primary + 4096;
    auto rows = mirror + 4096;
    auto other = rows + 4096;
    const auto headerOK = [](const uint8_t *p, uint64_t here, uint64_t there, uint64_t table, uint32_t entries) {
        return !memcmp(p,"EFI PART",8) && le32(p+8)==0x10000 && le32(p+12)==92 &&
               rootCrc32(p,92,true)==le32(p+16) && !le32(p+20) &&
               le64(p+24)==here && le64(p+32)==there && le64(p+40)==6 && le64(p+48)==lapis::last &&
               (le64(p+56) || le64(p+64)) && le64(p+72)==table &&
               le32(p+80)==32 && le32(p+84)==128 && le32(p+88)==entries;
    };
    if (!readBlock(1,primary) || !headerOK(primary,1,lapis::capacity-1,2,expectedEntries) ||
        le32(primary+16)!=expectedHeader || !readBlock(lapis::capacity-1,mirror) ||
        !headerOK(mirror,lapis::capacity-1,1,lapis::capacity-5,expectedEntries) ||
        memcmp(primary+56,mirror+56,16) || !readBlock(2,rows) ||
        !readBlock(lapis::capacity-5,other) || memcmp(rows,other,4096) ||
        rootCrc32(rows,4096)!=expectedEntries) return false;
    // Require the original contiguous prefix and only the aligned replacement
    // in slot 16. Check full UTF-16LE fields, including the zero-fill.
    static constexpr uint64_t ends[] = {
        773,901,77701,81797,81799,89991,90247,90375,90503,5857671,
        5857687,5857703,5874087,5939623,5972391,lapis::last
    };
    static const char *const names[] = {
        "proinfo","lenovolock","lenovocust","lenovoraw","ssd","persist","misc","keystore",
        "frp","super","vbmeta_system_a","vbmeta_system_b","metadata","rawdump","pstoredump","unixnu"
    };
    static constexpr uint8_t type[] = {0xaf,0x3d,0xc6,0x0f,0x83,0x84,0x72,0x47,
                                       0x8e,0x79,0x3d,0x69,0xd8,0x47,0x7d,0xe4};
    for (unsigned i=0;i<16;++i) {
        const uint8_t *e=rows+128*i;
        const uint64_t first=i==15 ? lapis::first : i ? ends[i-1]+1 : 6;
        if (!rootEntryUsed(e) || !(le64(e+16) || le64(e+24)) ||
            le64(e+32)!=first || le64(e+40)!=ends[i]) return false;
        for (unsigned j=0;j<i;++j) if (!memcmp(rows+128*j+16,e+16,16)) return false;
        size_t count=strlen(names[i]);
        for (unsigned j=0;j<36;++j) {
            if (e[56+2*j]!=(j<count ? static_cast<uint8_t>(names[i][j]) : 0) || e[57+2*j]) return false;
        }
        if (i==15 && (memcmp(e,type,sizeof(type)) || le64(e+48))) return false;
    }
    for (unsigned i=16*128;i<4096;++i) if (rows[i]) return false;
    return true;
}
