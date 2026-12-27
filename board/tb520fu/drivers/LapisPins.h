// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// SM8650 register definitions checked against linux-lapis@48173af5.
// The worker and power handler serialize all operations. The optional IRQ
// helpers are only exercised offline until the Lapis PDC route is confirmed.
#pragma once
#include "LapisTouch.h"

enum {
    LAPIS_TLMM = 0x0f100000, LAPIS_PIN_STEP = 4096,
    LAPIS_GPIO_CFG = 0, LAPIS_GPIO_IO = 4, LAPIS_IRQ_CFG = 8, LAPIS_IRQ_STATUS = 12,
    LAPIS_DISP_ID = 125, LAPIS_SPI_MISO = 48, LAPIS_SPI_CS = 51,
    LAPIS_VOTES = 0x152008, LAPIS_WRAP2X = 0x123154, LAPIS_WRAP = 0x123144,
    LAPIS_MAHB = 0x12313c, LAPIS_SAHB = 0x123140, LAPIS_SE4 = 0x1183bc,
    LAPIS_CMD = 0x1183c8, LAPIS_RCG = 0x1183cc,
    LAPIS_SE_VOTE = (1u<<26), LAPIS_WRAP_VOTE = (15u<<18),
    LAPIS_QUP_VOTES = LAPIS_SE_VOTE | LAPIS_WRAP_VOTE,
    LAPIS_MUX = 15u<<2, LAPIS_OE = 1u<<9,
    LAPIS_IRQ_MASK = 0x71f, LAPIS_IRQ_FALLING = (3u<<8)|(1u<<4)|(2u<<2)|(1u<<1),
};
static inline uint32_t lapis_gpio(unsigned pin, unsigned off)
{
    return LAPIS_TLMM + LAPIS_PIN_STEP*pin + off;
}
struct lapis_pin_io {
    void *ctx;
    uint32_t (*read)(void *,uint32_t addr);
    void (*write)(void *,uint32_t addr,uint32_t val);
};
struct lapis_pin_state {
    struct lapis_pin_io io;
    uint32_t saved_irq;
    unsigned armed, owns_irq;
};

static inline int lapis_panel_live(const struct lapis_pin_io *io)
{
    const uint32_t panel=io->read(io->ctx,lapis_gpio(LAPIS_PANEL_RESET,LAPIS_GPIO_CFG));
    const uint32_t detect=io->read(io->ctx,lapis_gpio(LAPIS_DISP_ID,LAPIS_GPIO_CFG));
    const uint32_t signal=io->read(io->ctx,lapis_gpio(LAPIS_PANEL_RESET,LAPIS_GPIO_IO));
    const uint32_t id=io->read(io->ctx,lapis_gpio(LAPIS_DISP_ID,LAPIS_GPIO_IO));
    // DISP_ID_DET must be sampled as an input. Never drive the display reset.
    return (detect & (LAPIS_MUX|LAPIS_OE))==0 && (panel & LAPIS_MUX)==0 &&
           signal!=UINT32_MAX && id!=UINT32_MAX && (id & 1) && (signal & (panel&LAPIS_OE ? 2u : 1u));
}

static inline int lapis_qup_live(const struct lapis_pin_io *io)
{
    uint32_t votes=io->read(io->ctx,LAPIS_VOTES);
    if (votes==UINT32_MAX || (votes&LAPIS_QUP_VOTES)!=LAPIS_QUP_VOTES) return 0;
    const uint32_t addr[]={LAPIS_WRAP2X,LAPIS_WRAP,LAPIS_MAHB,LAPIS_SAHB,LAPIS_SE4};
    for (unsigned i=0;i<5;++i) {
        uint32_t cb=io->read(io->ctx,addr[i]);
        if (cb==UINT32_MAX || ((cb>>31) && !((i==2 || i==3) && (cb&2)))) return 0;
    }
    // Only adopt an existing undivided 19.2 MHz CXO source, no M/N fraction.
    uint32_t cmd=io->read(io->ctx,LAPIS_CMD);
    uint32_t cfg=io->read(io->ctx,LAPIS_RCG);
    // Avoid observing a new divider while its update is still in progress.
    return !(cmd&0x800000f1u) && (cfg & 0x371fu)<=1u && io->read(io->ctx,LAPIS_CMD)==cmd;
}

static inline int lapis_pinmux_ready(const struct lapis_pin_io *io)
{
    // Never claim pins already assigned to a different function.
    for (unsigned pin=LAPIS_SPI_MISO; pin<=LAPIS_SPI_CS; ++pin) {
        uint32_t cfg=io->read(io->ctx,lapis_gpio(pin,LAPIS_GPIO_CFG));
        if ((cfg & LAPIS_MUX)!=4u) return 0;
    }
    uint32_t rst=io->read(io->ctx,lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_CFG));
    uint32_t irq=io->read(io->ctx,lapis_gpio(LAPIS_TS_IRQ,LAPIS_GPIO_CFG));
    return (rst&(LAPIS_OE|LAPIS_MUX))==LAPIS_OE && !(irq&(LAPIS_OE|LAPIS_MUX));
}

static inline int lapis_set_reset(void *ctx,unsigned pin,unsigned high)
{
    struct lapis_pin_state *pins=(struct lapis_pin_state *)ctx;
    if (!pins || pin!=LAPIS_TS_RESET || high>1 || !lapis_panel_live(&pins->io) ||
        !lapis_pinmux_ready(&pins->io)) return TB710FU_NVT_ERR_PARAM;
    uint32_t addr=lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_IO);
    uint32_t v=pins->io.read(pins->io.ctx,addr);
    if (v==UINT32_MAX) return TB710FU_NVT_ERR_BUS;
    pins->io.write(pins->io.ctx,addr,(v&~2u)|(high<<1));
    v=pins->io.read(pins->io.ctx,addr);
    return v==UINT32_MAX || ((v>>1)&1)!=high ? TB710FU_NVT_ERR_BUS : 0;
}

static inline int lapis_irq_gate(struct lapis_pin_state *pins,unsigned intid,unsigned pin,unsigned enable)
{
    if (!pins || intid!=LAPIS_TS_INTID || pin!=LAPIS_TS_IRQ || enable>1)
        return TB710FU_NVT_ERR_PARAM;
    const struct lapis_pin_io *io=&pins->io;
    const uint32_t cfg=lapis_gpio(pin,LAPIS_IRQ_CFG);
    const uint32_t status=lapis_gpio(pin,LAPIS_IRQ_STATUS);
    if (!enable && !pins->owns_irq) return 0;
    uint32_t old=io->read(io->ctx,cfg);
    if (old==UINT32_MAX) return TB710FU_NVT_ERR_BUS;
    if (enable) {
        if (pins->owns_irq || (old&1u) || !lapis_panel_live(io) || !lapis_pinmux_ready(io) ||
            !lapis_qup_live(io)) return TB710FU_NVT_ERR_STATE;
        pins->saved_irq=old;
        pins->owns_irq=1;
        uint32_t next=(old&~(uint32_t)LAPIS_IRQ_MASK)|LAPIS_IRQ_FALLING;
        io->write(io->ctx,cfg,next);
        if (io->read(io->ctx,cfg)==next) {
            io->write(io->ctx,status,0);
            __atomic_store_n(&pins->armed,1u,__ATOMIC_RELEASE);
            io->write(io->ctx,cfg,next|1);
            if (io->read(io->ctx,cfg)==(next|1)) return 0;
        }
    }
    // Restore only the fields we control. Leave wake and unrelated target bits intact.
    __atomic_store_n(&pins->armed,0u,__ATOMIC_RELEASE);
    uint32_t current=io->read(io->ctx,cfg);
    if (current==UINT32_MAX) return TB710FU_NVT_ERR_BUS;
    uint32_t restored=(current&~(uint32_t)LAPIS_IRQ_MASK)|(pins->saved_irq&LAPIS_IRQ_MASK);
    io->write(io->ctx,cfg,restored);
    if (io->read(io->ctx,cfg)!=restored) return TB710FU_NVT_ERR_BUS;
    io->write(io->ctx,status,0);
    pins->owns_irq=0;
    return enable ? TB710FU_NVT_ERR_BUS : 0;
}

static inline int lapis_ack_touch(struct lapis_pin_state *pins)
{
    if (!__atomic_load_n(&pins->armed,__ATOMIC_ACQUIRE)) return 0;
    const uint32_t addr=lapis_gpio(LAPIS_TS_IRQ,LAPIS_IRQ_STATUS);
    uint32_t v=pins->io.read(pins->io.ctx,addr);
    if (v==UINT32_MAX || !(v&1)) return 0;
    pins->io.write(pins->io.ctx,addr,0);
    return 1;
}
