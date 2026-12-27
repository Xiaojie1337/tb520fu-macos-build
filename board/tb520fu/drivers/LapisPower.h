// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Upstream-Ref: Linux SM8650 GCC/GDSC/UFS @ 48173af51b28bd9b8b399d4ee8f90d06c0d333ca
// Read-only qualification of firmware state. No rail, clock, reset or queue writes.
#pragma once
#include <stdint.h>
#ifndef NATIVE_UFS_GCC_UFS_H
#include "GccUfs.h"
#endif

namespace lapis {
static_assert(GCC_BASE == 0x100000 && GCC_UFS_PHY_GDSCR == 0x77004 &&
              GCC_UFS_MEM_PHY_GDSCR == 0x9e000 && UFS_HC_BASE == 0x1d84000 &&
              UFS_HC_SIZE == 0x3000, "SM8650 UFS regions");
static_assert(GCC_UFS_PHY_AHB_ENABLE == 0x77024 && GCC_UFS_PHY_AXI_ENABLE == 0x77018 &&
              GCC_AGGRE_UFS_PHY_AXI_ENABLE == 0x770e4, "SM8650 GCC branches");
constexpr unsigned kGccRegion=0x77000;
constexpr unsigned kPhyRegion=0x9e000;
constexpr unsigned kAttempts=201; // At most 200 delays of 10 us per qualification.

static inline bool powerComplete(uint32_t cfg) {
    // These two domains use POLL_CFG_GDSCR, status is in GDSCR + 4.
    return (cfg & 0x18000u)==0x10000u && cfg!=UINT32_MAX;
}
static inline bool branchReady(uint32_t cbcr) {
    // Enabled HW-gated branches may legitimately show CLK_OFF while idle.
    return cbcr!=UINT32_MAX && (cbcr & GCC_UFS_BRANCH_ENABLE_BIT) &&
           (!(cbcr & 0x80000000u) || (cbcr & 2u));
}
template<class ReadGcc,class Pause>
static bool powerStable(ReadGcc readGcc,Pause delay) {
    unsigned steady=0;
    for (unsigned i=0;i<kAttempts;++i) {
        const bool good=powerComplete(readGcc(GCC_UFS_PHY_GDSCR+4)) &&
            powerComplete(readGcc(GCC_UFS_MEM_PHY_GDSCR+4)) &&
            branchReady(readGcc(GCC_UFS_PHY_AHB_ENABLE)) &&
            branchReady(readGcc(GCC_UFS_PHY_AXI_ENABLE)) &&
            branchReady(readGcc(GCC_AGGRE_UFS_PHY_AXI_ENABLE)) &&
            powerComplete(readGcc(GCC_UFS_MEM_PHY_GDSCR+4)) &&
            powerComplete(readGcc(GCC_UFS_PHY_GDSCR+4));
        if (good && ++steady==2) return true;
        if (!good) steady=0;
        if (i+1!=kAttempts) delay(10u);
    }
    return false;
}
template<class ReadHci>
static bool legacyQueue(ReadHci rd,uint32_t &qualifiedCaps) {
    // UFSHCI CAP.MCQS advertises capability. MEM_CFG.MCQ_MODE_SELECT is active
    // mode. In MCQ mode the two legacy doorbells do not establish idleness.
    const uint32_t caps=rd(0);
    if (!caps || caps==UINT32_MAX || (qualifiedCaps && qualifiedCaps!=caps)) return false;
    if (caps & 0x40000000u) {
        const uint32_t cfg=rd(0x300);
        if ((cfg & 1u) || cfg==UINT32_MAX || rd(0x300)!=cfg) return false;
    }
    if (rd(0)!=caps) return false;
    qualifiedCaps=caps;
    return true;
}

template<class ReadGcc,class Pause,class ReadHci>
static bool qualifyUfs(ReadGcc readGcc,Pause delay,ReadHci readHci,uint32_t &qualifiedCaps,const char **why) {
    if (!powerStable(readGcc,delay)) {
        *why="TB520FU UFS power or clock unavailable";
        return false;
    }
    if (!legacyQueue(readHci,qualifiedCaps)) {
        *why="TB520FU UFS incompatible queue state";
        return false;
    }
    return true;
}
} // namespace lapis
