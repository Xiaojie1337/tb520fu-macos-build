// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay TLMM and GCC transactions only. No GENI registers are in this model.
#include "LapisBus.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct regs {
    uint32_t addr[40],v[40];
    unsigned count,writes,fail_at,waits,delay,change_owner,read_at,reads;
};
static const uint32_t cfg[]={0xf130000,0xf131000,0xf132000,0xf133000,0xf1a2000,0xf1a1000};
static uint32_t *slot(struct regs *s,uint32_t address)
{
    for (unsigned i=0;i<s->count;i++) if (s->addr[i]==address) return s->v+i;
    assert(s->count<40);
    s->addr[s->count]=address;
    return s->v+s->count++;
}
static uint32_t load(void *ctx,uint32_t address)
{
    struct regs *s=ctx;
    unsigned count=s->count;
    uint32_t value=*slot(s,address);
    assert(count==s->count);
    return ++s->reads==s->read_at ? UINT32_MAX : value;
}
static void store(void *ctx,uint32_t address,uint32_t value)
{
    struct regs *s=ctx;
    unsigned count=s->count;
    uint32_t *old=slot(s,address);
    assert(count==s->count && lapis_bus_write_allowed(address));
    uint32_t mask=address==0x152008 ? 0x43c0000u : address==0xf1a1004 ? 2u : 0u;
    for (unsigned i=0;i<6;i++) if (address==cfg[i]) mask=i==5 ? 0x200u : 0x3ffu;
    assert(mask && !((*old^value)&~mask));
    if (address==0xf1a1000 && (value&0x200)) assert(*slot(s,0xf1a1004)&2);
    if (++s->writes!=s->fail_at) *old=value;
}
static void pause_us(void *ctx,unsigned us)
{
    struct regs *s=ctx;
    assert(us==1000);
    if (++s->waits==s->delay) *slot(s,0x1183bc)=1;
    if (s->change_owner) *slot(s,0xf132000)=8;
}
static void setup(struct regs *s,struct lapis_bus *b)
{
    memset(s,0,sizeof(*s));
    memset(b,0,sizeof(*b));
    b->pins.io=(struct lapis_pin_io){s,load,store};
    const uint32_t defaults[][2]={
        {0xf17d000,0},{0xf17d004,1},{0xf185000,0x200},{0xf185004,2},{0xf1a1004,0},
        {0x152008,0x41},{0x123154,1},{0x123144,1},{0x12313c,0x80000002},
        {0x123140,1},{0x1183bc,1},{0x1183c8,0},{0x1183cc,1}
    };
    for (unsigned i=0;i<sizeof(defaults)/sizeof(*defaults);i++)
        *slot(s,defaults[i][0])=defaults[i][1];
    for (unsigned i=0;i<6;i++) {
        *slot(s,cfg[i])=0x4001;
        *slot(s,cfg[i]+8)=0x80;
    }
}
static void clean(struct regs *s,const struct regs *original,struct lapis_bus *b)
{
    assert(!b->ready && !b->polling && !b->changed && !b->added && !b->latch_owned);
    assert(s->count==original->count && !memcmp(s->v,original->v,sizeof(s->v)));
}
int main(void)
{
    struct lapis_bus b;
    struct regs s,original;
    unsigned cold_writes=0;
    for (unsigned votes=0;votes<32;votes++) {
        setup(&s,&b);
        *slot(&s,0x152008)|=((votes&15)<<18)|((votes&16)<<22);
        original=s;
        assert(!lapis_bus_acquire(&b,pause_us) && lapis_bus_live(&b));
        if (!votes) cold_writes=s.writes;
        for (unsigned i=0;i<4;i++) assert(*slot(&s,cfg[i])==0x4084);
        assert(*slot(&s,cfg[4])==0x40c0 && *slot(&s,cfg[5])==0x4201);
        assert(lapis_bus_acquire(&b,pause_us)<0 && lapis_poll_gate(&b,240,161,1)<0);
        assert(!lapis_poll_gate(&b,240,162,1) && lapis_poll_gate(&b,240,162,1)<0);
        assert(lapis_bus_release(&b)<0 && b.ready && b.polling);
        assert(!lapis_set_reset(&b.pins,161,0) && !lapis_set_reset(&b.pins,161,1));
        assert(!lapis_poll_gate(&b,240,162,0) && !lapis_bus_release(&b));
        clean(&s,&original,&b);
    }
    assert(cold_writes==8);
    for (unsigned i=1;i<=cold_writes;i++) {
        setup(&s,&b); original=s; s.fail_at=i;
        assert(lapis_bus_acquire(&b,pause_us)<0);
        clean(&s,&original,&b);
        setup(&s,&b); original=s;
        assert(!lapis_bus_acquire(&b,pause_us));
        s.fail_at=s.writes+i;
        assert(lapis_bus_release(&b)<0 && !b.ready);
        assert(!lapis_bus_release(&b));
        clean(&s,&original,&b);
    }
    for (unsigned i=0;i<6;i++) {
        const uint32_t bad[]={8,0x800,0xffffffff};
        for (unsigned n=0;n<3;n++) {
            setup(&s,&b); *slot(&s,cfg[i])=bad[n];
            assert(lapis_bus_acquire(&b,pause_us)<0 && !s.writes);
        }
        setup(&s,&b); *slot(&s,cfg[i]+8)|=1;
        assert(lapis_bus_acquire(&b,pause_us)<0 && !s.writes);
        if (i<5) {
            setup(&s,&b); *slot(&s,cfg[i])=0x200;
            assert(lapis_bus_acquire(&b,pause_us)<0 && !s.writes);
        }
    }
    for (unsigned ticks=1;ticks<=26;ticks++) {
        setup(&s,&b); s.delay=ticks;
        *slot(&s,0x1183bc)=0x80000000u;
        assert((lapis_bus_acquire(&b,pause_us)==0)==(ticks<=25));
        assert(s.waits==(ticks<=25 ? ticks : 25) && !lapis_bus_release(&b));
        assert(*slot(&s,0x152008)==0x41 && !b.ready);
    }
    const uint32_t faults[]={0x123154,0x123144,0x12313c,0x123140,0x1183bc,0x1183c8,0x1183cc};
    for (unsigned i=0;i<sizeof(faults)/sizeof(*faults);i++) {
        setup(&s,&b); *slot(&s,faults[i])=0xffffffffu; original=s;
        assert(lapis_bus_acquire(&b,pause_us)==TB710FU_NVT_ERR_TIMEOUT);
        clean(&s,&original,&b);
    }
    setup(&s,&b); original=s;
    assert(!lapis_bus_acquire(&b,pause_us));
    unsigned reads=s.reads;
    for (unsigned i=1;i<=reads;i++) {
        setup(&s,&b); s.read_at=i;
        int rc=lapis_bus_acquire(&b,pause_us);
        if (!rc) assert(lapis_bus_live(&b));
        assert(!lapis_bus_release(&b));
        clean(&s,&original,&b);
    }
    setup(&s,&b); s.change_owner=1; s.delay=2; *slot(&s,0x1183bc)=0x80000000;
    assert(lapis_bus_acquire(&b,pause_us)<0 && *slot(&s,0xf132000)==8);
    assert(*slot(&s,0x152008)==0x41);
    setup(&s,&b); *slot(&s,0xf17d004)=0;
    assert(lapis_bus_acquire(&b,pause_us)<0 && !s.writes);
    setup(&s,&b); *slot(&s,0x1183cc)=0x101;
    assert(lapis_bus_acquire(&b,pause_us)<0 && !b.ready && s.waits==25);
    setup(&s,&b); assert(!lapis_bus_acquire(&b,pause_us));
    *slot(&s,0x152008)|=(1u<<28)|8;
    *slot(&s,0x1183c8)=1;
    assert(!lapis_bus_live(&b) && lapis_poll_gate(&b,240,162,1)<0);
    assert(!lapis_bus_release(&b) && *slot(&s,0x152008)==0x103c0049);
    assert(!lapis_bus_write_allowed(0xf185004) && !lapis_bus_write_allowed(0xf1a2008));
    printf("PASS: 32 vote combinations, 16 lost writes, %u transient reads, 26 clock delays, shared wrapper and GPIO rollback\n",reads);
    return 0;
}
