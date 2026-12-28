// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
#pragma once
#include <stdint.h>
#include <stddef.h>
#include "Tb710fuAcf.h"
#ifdef __cplusplus
extern "C" {
#endif

enum {
    LAPIS_WIDTH = 2944, LAPIS_HEIGHT = 1840, LAPIS_ROW_BYTES = 11776,
    LAPIS_FRAME_BYTES = 21667840, LAPIS_SPLASH_BYTES = 0x02b00000,
    LAPIS_GOP_BGRX = 1, LAPIS_AMP_COUNT = 6, LAPIS_CORE_COUNT = 8,
    LAPIS_UART10 = 0x888000, LAPIS_I2C6 = 0xa98000, LAPIS_I2C7 = 0xa9c000
};
#define LAPIS_GOP_BASE UINT64_C(0xd5100000)
// NativeLegacyDisplay::containerID for our ADT without unique-chip-id.
// Validate the generated EDID and the runtime string before registration.
#define LAPIS_DISPLAY_CONTAINER "2FF8CF9B-F12E-5990-8E08-C41910E3203D"
struct lapis_gop {
    uint64_t phys, size;
    uint32_t width, height, stride, format;
};
struct lapis_mode {
    unsigned rate, htotal, vtotal, clock_khz;
};
struct lapis_amp {
    uint32_t bus;
    uint8_t addr, channel, reset;
};
struct lapis_cpu {
    uint32_t mpidr, epss;
    unsigned domain, slot;
};
const struct lapis_mode *lapis_mode_for_rate(unsigned hz);
int lapis_gop_size(const struct lapis_gop *, uint64_t *visible);
int lapis_gop_blit(const struct lapis_gop *, volatile uint32_t *screen,
                   const uint32_t *bgrx, size_t bytes, unsigned stride,
                   unsigned x, unsigned y, unsigned width, unsigned height);
int lapis_map_cpus(const uint32_t *regs, size_t count, struct lapis_cpu *cpus);
const struct lapis_amp *lapis_amp_by_address(uint32_t bus, unsigned addr);
int lapis_amp_profiles(Tb710fuAcf *acf, const uint8_t *source, uint32_t size);
#ifdef __cplusplus
}
#endif
