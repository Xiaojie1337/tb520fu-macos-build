// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
#include "LapisBoard.h"
#include "Tb710fuPowerPolicy.h"

static_assert(TbPower::sm8650DomainForMpidr(0x000)==0 && TbPower::sm8650DomainForMpidr(0x100)==0,"A520");
static_assert(TbPower::sm8650DomainForMpidr(0x200)==3 && TbPower::sm8650DomainForMpidr(0x300)==3 &&
              TbPower::sm8650DomainForMpidr(0x400)==3,"A720 high");
static_assert(TbPower::sm8650DomainForMpidr(0x500)==1 && TbPower::sm8650DomainForMpidr(0x600)==1,"A720 low");
static_assert(TbPower::sm8650DomainForMpidr(0x700)==2,"X4");

extern "C" int lapis_map_cpus(const uint32_t *regs, size_t count, struct lapis_cpu *cpus)
{
    if (!regs || !cpus || count != LAPIS_CORE_COUNT) return 0;
    constexpr unsigned first[] = {0,5,7,2}, slots[] = {2,2,1,3};
    unsigned seen = 0;
    lapis_cpu checked[LAPIS_CORE_COUNT];
    for (unsigned i=0; i<count; ++i) {
        uint32_t mpidr = regs[i];
        if (mpidr & ~0x700u) return 0;
        unsigned index = mpidr >> 8;
        if (seen & (1u << index)) return 0;
        seen |= 1u << index;
        unsigned d = static_cast<unsigned>(TbPower::sm8650DomainForMpidr(mpidr));
        if (d >= 4 || index < first[d] || index - first[d] >= slots[d]) return 0;
        checked[i] = {mpidr,0x17d91000u + 0x1000u*d,d,index-first[d]};
    }
    if (seen != 255) return 0;
    for (unsigned i=0; i<count; ++i) cpus[i] = checked[i];
    return 1;
}
