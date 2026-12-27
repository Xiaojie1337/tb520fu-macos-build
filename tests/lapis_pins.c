// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "LapisPins.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
struct regs {
    uint32_t value[32],address[32];
    unsigned count,reads,writes,ignore_enable;
};
static uint32_t *reg(struct regs *r,uint32_t addr)
{
    for (unsigned i=0;i<r->count;i++) if (r->address[i]==addr) return &r->value[i];
    assert(r->count<32);
    r->address[r->count]=addr;
    return &r->value[r->count++];
}
static uint32_t read_pin(void *ctx,uint32_t addr)
{
    struct regs *r=ctx;
    ++r->reads;
    unsigned n=r->count;
    uint32_t v=*reg(r,addr);
    assert(n==r->count);
    return v;
}
static void write_pin(void *ctx,uint32_t addr,uint32_t v)
{
    struct regs *r=ctx;
    assert(addr==0xf1a1004 || addr==0xf1a2008 || addr==0xf1a200c);
    if (addr==0xf1a200c) assert(!v);
    ++r->writes;
    if (r->ignore_enable && addr==0xf1a2008 && (v&1)) return;
    *reg(r,addr)=v;
}
int main(void)
{
    struct regs regs={0};
    struct lapis_pin_state pins={.io={&regs,read_pin,write_pin}};
    struct lapis_pin_io *io=&pins.io;
    // Explicit numeric addresses are independent of the production offset calculation.
    const uint32_t init[][2]={
        {0xf17d000,0},{0xf17d004,1},{0xf185000,0x200},{0xf185004,2},
        {0xf1a1000,0x200},{0xf1a1004,2},{0xf1a2000,0xc0},{0xf1a2008,0x80},{0xf1a200c,0},
        {0xf130000,4},{0xf131000,4},{0xf132000,4},{0xf133000,4},
        {0x152008,0x43c0000},{0x123154,1},{0x123144,1},{0x12313c,0x80000002},
        {0x123140,1},{0x1183bc,1},{0x1183c8,0},{0x1183cc,1}
    };
    for (unsigned i=0;i<sizeof(init)/sizeof(*init);i++) *reg(&regs,init[i][0])=init[i][1];
    assert(lapis_panel_live(io) && lapis_pinmux_ready(io) && lapis_qup_live(io));
    for (unsigned i=0;i<regs.count;i++) {
        uint32_t before=regs.value[i];
        regs.value[i]=UINT32_MAX;
        if (regs.address[i]!=0xf1a1004 && regs.address[i]!=0xf1a200c)
            assert(lapis_irq_gate(&pins,240,162,1)<0 && !pins.armed && !regs.writes);
        regs.value[i]=before;
    }
    for (unsigned i=0;i<4;i++) {
        *reg(&regs,0xf130000+4096*i)=0;
        assert(!lapis_pinmux_ready(io));
        *reg(&regs,0xf130000+4096*i)=4;
    }
    *reg(&regs,0xf17d004)=0;
    assert(!lapis_panel_live(io) && lapis_set_reset(&pins,161,0)<0);
    *reg(&regs,0xf17d004)=1;
    *reg(&regs,0xf185004)=0;
    assert(!lapis_panel_live(io) && lapis_set_reset(&pins,161,1)<0);
    *reg(&regs,0xf185004)=2;
    for (unsigned bit=0;bit<32;bit++) {
        if (!(0x43c0000u&(1u<<bit))) continue;
        *reg(&regs,0x152008)=0x43c0000u^(1u<<bit);
        assert(!lapis_qup_live(io));
    }
    *reg(&regs,0x152008)=0x43c0000;
    *reg(&regs,0x1183cc)=0x101;
    assert(!lapis_qup_live(io));
    *reg(&regs,0x1183cc)=1;
    *reg(&regs,0xf1a2008)=0x81;
    assert(lapis_irq_gate(&pins,240,162,1)<0 && !pins.owns_irq);
    assert(!lapis_irq_gate(&pins,240,162,0));
    *reg(&regs,0xf1a2008)=0x80;
    assert(lapis_irq_gate(&pins,389,162,1)<0 && lapis_irq_gate(&pins,240,161,1)<0);
    assert(lapis_set_reset(&pins,133,1)<0 && lapis_set_reset(&pins,125,0)<0 && !regs.writes);
    assert(!lapis_set_reset(&pins,161,0) && !lapis_set_reset(&pins,161,1));
    regs.ignore_enable=1;
    assert(lapis_irq_gate(&pins,240,162,1)<0 && !pins.owns_irq && !pins.armed);
    assert(*reg(&regs,0xf1a2008)==0x80);
    regs.ignore_enable=0;
    for (uint32_t old=0;old<2048;old+=2) {
        *reg(&regs,0xf1a2008)=old;
        assert(!lapis_irq_gate(&pins,240,162,1) && pins.armed);
        assert(*reg(&regs,0xf1a2008)==((old&~0x71fu)|0x31bu));
        assert(!lapis_ack_touch(&pins));
        *reg(&regs,0xf1a200c)=1;
        assert(lapis_ack_touch(&pins) && !lapis_ack_touch(&pins));
        assert(!lapis_irq_gate(&pins,240,162,0) && !pins.armed && !pins.owns_irq);
        assert(*reg(&regs,0xf1a2008)==old);
        unsigned n=regs.reads;
        assert(!lapis_ack_touch(&pins) && regs.reads==n);
    }
    puts("PASS: Tianma identification, live clocks, SE4 mux, GPIO161 reset and 1024 GPIO162 IRQ save/restore cases");
}
