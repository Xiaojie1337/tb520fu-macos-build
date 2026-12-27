// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// GPIO and branch roles from linux-lapis@48173af51b28bd9b8b399d4ee8f90d06c0d333ca.
// All calls are serialized by the transport IOLock, including sleep/wake.
#pragma once
#include "LapisPins.h"

enum {
    LAPIS_ENGINE_VOTES=0xffu<<22, LAPIS_DRIVE=7u<<6, LAPIS_PULL=3,
    LAPIS_EGPIO_PRESENT=1u<<11, LAPIS_EGPIO_ENABLE=1u<<12,
    LAPIS_PIN_FIELDS=LAPIS_DRIVE|LAPIS_PULL|LAPIS_MUX|LAPIS_OE,
    LAPIS_SPI_CONFIG=(2u<<6)|4u, LAPIS_EVENT_CONFIG=3u<<6,
    LAPIS_BUS_PINS=6, LAPIS_RESET_INDEX=5, LAPIS_EVENT_INDEX=4
};
struct lapis_bus {
    struct lapis_pin_state pins;
    uint32_t saved[LAPIS_BUS_PINS],latch,added;
    unsigned changed,latch_owned,ready,polling;
};

static inline unsigned lapis_bus_pin(unsigned i)
{
    return i<4 ? LAPIS_SPI_MISO+i : i==LAPIS_EVENT_INDEX ? LAPIS_TS_IRQ : LAPIS_TS_RESET;
}
static inline uint32_t lapis_bus_mask(unsigned i)
{
    return i==LAPIS_RESET_INDEX ? (uint32_t)LAPIS_OE : (uint32_t)LAPIS_PIN_FIELDS;
}
static inline uint32_t lapis_bus_config(unsigned i)
{
    if (i<4) return LAPIS_SPI_CONFIG;
    if (i==LAPIS_EVENT_INDEX) return LAPIS_EVENT_CONFIG;
    return LAPIS_OE;
}
static inline int lapis_bus_write_allowed(uint32_t addr)
{
    if (addr==LAPIS_VOTES || addr==lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_IO)) return 1;
    for (unsigned i=0;i<LAPIS_BUS_PINS;i++)
        if (addr==lapis_gpio(lapis_bus_pin(i),LAPIS_GPIO_CFG)) return 1;
    return 0;
}
static inline int lapis_owned_pin(uint32_t v)
{
    return v!=UINT32_MAX && (v&(LAPIS_EGPIO_PRESENT|LAPIS_EGPIO_ENABLE))!=LAPIS_EGPIO_PRESENT;
}
static inline int lapis_bus_masked(const struct lapis_pin_io *io,uint32_t addr,
                                   uint32_t mask,uint32_t value)
{
    if (!lapis_bus_write_allowed(addr)) return TB710FU_NVT_ERR_PARAM;
    uint32_t now=io->read(io->ctx,addr);
    if (now==UINT32_MAX) return TB710FU_NVT_ERR_BUS;
    uint32_t next=(now&~mask)|(value&mask);
    if (now!=next) io->write(io->ctx,addr,next);
    uint32_t after=io->read(io->ctx,addr);
    return after==UINT32_MAX || ((after^next)&mask) ? TB710FU_NVT_ERR_BUS : 0;
}
static inline int lapis_bus_live(const struct lapis_bus *bus)
{
    const struct lapis_pin_io *io=&bus->pins.io;
    if (!bus->ready || !lapis_panel_live(io) || !lapis_qup_live(io)) return 0;
    for (unsigned i=0;i<LAPIS_BUS_PINS;i++) {
        unsigned pin=lapis_bus_pin(i);
        uint32_t v=io->read(io->ctx,lapis_gpio(pin,LAPIS_GPIO_CFG));
        if (!lapis_owned_pin(v) || (v&lapis_bus_mask(i))!=lapis_bus_config(i) ||
            (i==LAPIS_RESET_INDEX && (v&LAPIS_MUX)) ||
            (io->read(io->ctx,lapis_gpio(pin,LAPIS_IRQ_CFG))&1u)) return 0;
    }
    return 1;
}

// No IRQ target programming or ACK on a shared summary line. Event delivery
// starts only after the same checks needed by the GENI transfer path.
static inline int lapis_poll_gate(void *ctx,unsigned intid,unsigned pin,unsigned on)
{
    struct lapis_bus *bus=(struct lapis_bus *)ctx;
    if (!bus || intid!=LAPIS_TS_INTID || pin!=LAPIS_TS_IRQ || on>1)
        return TB710FU_NVT_ERR_PARAM;
    if (on && (bus->polling || !lapis_bus_live(bus))) return TB710FU_NVT_ERR_STATE;
    bus->polling=on;
    return 0;
}

static inline int lapis_bus_release(struct lapis_bus *bus)
{
    const struct lapis_pin_io *io=&bus->pins.io;
    if (bus->polling) return TB710FU_NVT_ERR_STATE;
    bus->ready=0;
    int status=0;
    for (unsigned n=LAPIS_BUS_PINS;n;n--) {
        unsigned i=n-1, bit=1u<<i;
        if (!(bus->changed&bit)) continue;
        uint32_t addr=lapis_gpio(lapis_bus_pin(i),LAPIS_GPIO_CFG);
        uint32_t v=io->read(io->ctx,addr),mask=lapis_bus_mask(i);
        // Leave a pin alone if another owner took it since acquisition.
        if (!lapis_owned_pin(v) || (i==LAPIS_RESET_INDEX && (v&LAPIS_MUX)) ||
            ((v&mask)!=lapis_bus_config(i) && ((v^bus->saved[i])&mask)) ||
            lapis_bus_masked(io,addr,mask,bus->saved[i])) {
            status=TB710FU_NVT_ERR_BUS;
            continue;
        }
        bus->changed&=~bit;
    }
    if (bus->latch_owned) {
        uint32_t reset=io->read(io->ctx,lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_CFG));
        if ((bus->changed&(1u<<LAPIS_RESET_INDEX)) || !lapis_owned_pin(reset) ||
            (reset&LAPIS_MUX) || ((reset^bus->saved[LAPIS_RESET_INDEX])&LAPIS_OE) ||
            lapis_bus_masked(io,lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_IO),2,bus->latch))
            status=TB710FU_NVT_ERR_BUS;
        else bus->latch_owned=0;
    }
    if (bus->added) {
        uint32_t now=io->read(io->ctx,LAPIS_VOTES);
        if (now==UINT32_MAX) return TB710FU_NVT_ERR_BUS;
        uint32_t drop=bus->added;
        // Another active serial engine needs the shared wrapper. Do not
        // withdraw its clock or any vote that predates this transaction.
        if (now&LAPIS_ENGINE_VOTES&~(uint32_t)LAPIS_SE_VOTE) drop&=~(uint32_t)LAPIS_WRAP_VOTE;
        if (drop && lapis_bus_masked(io,LAPIS_VOTES,drop,0)) return TB710FU_NVT_ERR_BUS;
        bus->added=0;
    }
    return status;
}

static inline int lapis_bus_acquire(struct lapis_bus *bus,void (*pause_us)(void *,unsigned))
{
    if (!bus || !pause_us || !bus->pins.io.read || !bus->pins.io.write)
        return TB710FU_NVT_ERR_PARAM;
    const struct lapis_pin_io *io=&bus->pins.io;
    if (bus->ready || bus->polling || bus->added || bus->changed || bus->latch_owned ||
        !lapis_panel_live(io)) return TB710FU_NVT_ERR_STATE;
    // Preflight every assignment before the first write. Do not claim an
    // active GPIO output, external owner, alternate mux or enabled IRQ.
    for (unsigned i=0;i<LAPIS_BUS_PINS;i++) {
        unsigned pin=lapis_bus_pin(i);
        uint32_t v=io->read(io->ctx,lapis_gpio(pin,LAPIS_GPIO_CFG));
        if (!lapis_owned_pin(v) || (io->read(io->ctx,lapis_gpio(pin,LAPIS_IRQ_CFG))&1u) ||
            ((v&LAPIS_MUX) && (i>=4 || (v&LAPIS_MUX)!=4u)) ||
            (i!=LAPIS_RESET_INDEX && !(v&LAPIS_MUX) && (v&LAPIS_OE)))
            return TB710FU_NVT_ERR_STATE;
        bus->saved[i]=v;
    }
    uint32_t latch=lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_IO);
    bus->latch=io->read(io->ctx,latch);
    uint32_t before=io->read(io->ctx,LAPIS_VOTES);
    if (bus->latch==UINT32_MAX || before==UINT32_MAX) return TB710FU_NVT_ERR_BUS;
    bus->added=LAPIS_QUP_VOTES&~before;
    int rc=lapis_bus_masked(io,LAPIS_VOTES,LAPIS_QUP_VOTES,LAPIS_QUP_VOTES);
    if (!rc) {
        for (unsigned n=0;n<25 && !lapis_qup_live(io);n++) pause_us(io->ctx,1000);
        if (!lapis_qup_live(io)) rc=TB710FU_NVT_ERR_TIMEOUT;
    }
    if (!rc && !lapis_panel_live(io)) rc=TB710FU_NVT_ERR_STATE;
    for (unsigned i=0;!rc && i<LAPIS_BUS_PINS;i++) {
        uint32_t addr=lapis_gpio(lapis_bus_pin(i),LAPIS_GPIO_CFG);
        if (io->read(io->ctx,addr)!=bus->saved[i] ||
            (io->read(io->ctx,lapis_gpio(lapis_bus_pin(i),LAPIS_IRQ_CFG))&1u)) {
            rc=TB710FU_NVT_ERR_STATE;
            break;
        }
        if (i==LAPIS_RESET_INDEX) {
            // Load the inactive level before enabling the output driver.
            bus->latch_owned=1;
            rc=lapis_bus_masked(io,latch,2,2);
            if (rc) break;
        }
        if ((bus->saved[i]&lapis_bus_mask(i))==lapis_bus_config(i)) continue;
        bus->changed|=1u<<i;
        rc=lapis_bus_masked(io,addr,lapis_bus_mask(i),lapis_bus_config(i));
    }
    if (!rc) {
        bus->ready=1;
        if (lapis_bus_live(bus)) return 0;
        rc=TB710FU_NVT_ERR_STATE;
    }
    int cleanup=lapis_bus_release(bus);
    return cleanup ? cleanup : rc;
}
