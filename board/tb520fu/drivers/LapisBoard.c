// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Firmware scanout only. No DSI reset, timing switch, regulator write or amplifier enable.
#include "LapisBoard.h"
#include "GopDisplayLayout.h"
#include "CdcHardware.h"
#include <string.h>

_Static_assert(LAPIS_WIDTH * 4 == LAPIS_ROW_BYTES, "unexpected stride");
_Static_assert(LAPIS_HEIGHT * LAPIS_ROW_BYTES == LAPIS_FRAME_BYTES, "unexpected frame");
_Static_assert(LAPIS_UART10 != LAPIS_I2C7, "pogo would collide with backlight and amps");
_Static_assert(TB710FU_USB_DWC3_BASE == 0x0a600000 && TB710FU_USB_DWC3_INTID == 165 &&
               TB710FU_USB_EUSB2_BASE == 0x088e3000, "DWC3 differs from Lapis");

const struct lapis_mode *lapis_mode_for_rate(unsigned hz)
{
    // Both DSI halves are included. Report an observed timing only.
    static const struct lapis_mode modes[] = {
        {120,3382,2050,831972}, {144,3178,2050,938146}, {90,3178,3280,938146},
        {60,3382,4100,831972}, {30,3382,8200,831972}
    };
    for (unsigned i=0; i<sizeof(modes)/sizeof(modes[0]); ++i)
        if (hz == modes[i].rate) return modes+i;
    return NULL;
}

int lapis_gop_size(const struct lapis_gop *g, uint64_t *visible)
{
    if (!g || !visible || g->phys != LAPIS_GOP_BASE || g->width != LAPIS_WIDTH ||
        g->height != LAPIS_HEIGHT || g->format != LAPIS_GOP_BGRX ||
        g->stride != LAPIS_ROW_BYTES || g->size > LAPIS_SPLASH_BYTES ||
        !tb710fu_gop_plane_span(0,g->stride,g->height,g->size,NULL,NULL)) return 0;
    *visible = (uint64_t)g->stride * g->height;
    return 1;
}

int lapis_gop_blit(const struct lapis_gop *g, volatile uint32_t *screen,
                   const uint32_t *bgrx, size_t bytes, unsigned stride,
                   unsigned x, unsigned y, unsigned width, unsigned height)
{
    uint64_t visible = 0;
    if (!lapis_gop_size(g,&visible) || !screen || !bgrx ||
        (((uintptr_t)screen|(uintptr_t)bgrx|stride) & 3u) || !width || !height ||
        x >= g->width || y >= g->height || width > g->width - x || height > g->height - y ||
        stride < 4u*width || (uint64_t)(height-1)*stride + 4u*width > bytes ||
        (uint64_t)(y+height-1)*g->stride + 4u*(x+width) > visible) return 0;
    for (unsigned row=0; row<height; ++row) {
        volatile uint32_t *to = screen + (size_t)(row+y)*(g->stride/4) + x;
        const uint32_t *from = bgrx + (size_t)row*(stride/4);
        for (unsigned col=0; col<width; ++col) to[col] = from[col];
    }
#if defined(__aarch64__)
    __asm__ volatile("dsb oshst" ::: "memory");
#endif
    return 1;
}

static const struct lapis_amp amps[] = {
    {LAPIS_I2C6,0x34,0,128}, {LAPIS_I2C6,0x35,4,128}, {LAPIS_I2C6,0x36,2,128},
    {LAPIS_I2C7,0x34,1,28},  {LAPIS_I2C7,0x35,3,28},  {LAPIS_I2C7,0x36,5,28}
};

const struct lapis_amp *lapis_amp_by_address(uint32_t bus, unsigned addr)
{
    for (unsigned i=0; i<LAPIS_AMP_COUNT; ++i)
        if (bus == amps[i].bus && addr == amps[i].addr) return amps+i;
    return NULL;
}

int lapis_amp_profiles(Tb710fuAcf *acf, const uint8_t *source, uint32_t size)
{
    if (!acf || !source || size != 5216 ||
        tb710fu_acf_open(acf,source,size,NULL,0) != Tb710fuAcfOk || acf->record_count != 12) return 0;
    unsigned mask = 0;
    for (unsigned i=0; i<LAPIS_AMP_COUNT; ++i) {
        unsigned ch = amps[i].channel;
        if (ch >= LAPIS_AMP_COUNT || (mask & (1u<<ch))) return 0;
        mask |= 1u<<ch;
        for (unsigned j=0; j<2; ++j) {
            const Tb710fuAcfRecord *p = tb710fu_acf_find(acf,(uint16_t)ch,(uint16_t)(j*10));
            if (!p || p->pairs != 75 || p->stride != 364 ||
                strcmp(p->model,"aw88461") || strcmp(p->profile_model,"AW88461")) return 0;
        }
    }
    return mask == 63;
}
