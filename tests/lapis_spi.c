// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the actual GENI FIFO, NT36532E download and event read using a simulated peripheral.
#include "LapisTouch.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static unsigned page, tick_count, writes, first, arm, complete, boot, ack, resets, frames, auto_busy;
static uint8_t ram[0x200000], event[120];
static unsigned armed, armed_at, arm_count, disarm_count, bad_arm, bad_report, accepted_fingers, accepted_pen;
static unsigned managed,sleep_count,reset_fault,reset_attempts,last_level;
static uint8_t lapis_slave(uint8_t byte, size_t pos)
{
    static unsigned reg;
    if (pos == 0) {
        assert((byte & 0x80)==0);
        reg = page+byte;
        if (reg==0x125800) frames++;
    }
    if (pos < 2) return 0;
    unsigned off=(unsigned)pos-2;
    assert(reg+off<sizeof ram);
    if (reg==0x1fb104) return ((uint8_t[]){14,0,0,0x32,0x65,3})[off];
    if (reg==0x1fb12c) return 0;
    if (reg==0x1fc925) {
        if (auto_busy) { --auto_busy; return 0x56; }
        return 0;
    }
    if (reg==0x125860 && boot) return !off ? 0xa0 : 0;
    if (reg==0x125850) return (ack>=2) ? 0 : 1;
    if (reg==0x125878) {
        assert(frames);
        if (!off) return 0x17;
        if (off==1) return 0xe8;
        if (off==12) return 0xf1;
        if (off==34) return 0x60;
        if (off==35) return 0x52;
    }
    if (reg==0x125800) { assert(off<120); return event[off]; }
    return ram[reg+off];
}

static void lapis_transaction(const uint8_t *p,size_t n,int reading)
{
    assert(n && n<=2049);
    if (reading) {
        if (page==0x125800 && !p[0]) assert(n==122);
        return;
    }
    if (*p==0xff && n==3) { page=(unsigned)p[1]<<15 | (unsigned)p[2]<<7; return; }
    assert(*p & 0x80);
    unsigned addr=page+(*p&0x7f);
    assert(addr+n-1<=sizeof ram);
    assert(addr!=0x11c450 && addr!=0x11c460);
    ++writes;
    if (addr==0x1fb43e) { assert(n==2 && p[1]==0x69); first++; }
    if (addr==0x1fc925) { assert(p[1]==0x56); auto_busy=2; }
    if (addr==0x125860) { assert(n==2 && !p[1] && !auto_busy); complete++; }
    if (addr==0x125850) {
        if (p[1]==0x11) { assert(!armed && managed && n==2); sleep_count++; }
        else if (p[1]==0xae) { assert(complete && n==2); arm++; }
        else {
            assert(p[1]==0x7b && p[2]==1 && n==3);
            if (managed) assert(armed && frames==armed_at+1);
            ack++;
        }
    }
    if (addr==0x1fb50d) { assert(arm && p[1]==1); boot++; }
    memcpy(ram+addr,p+1,n-1);
}

// Generated from the exact pinned GENI model with the slave callbacks above.
#include "lapis_geni_model.h"

static void elapsed(void *ctx,unsigned us)
{
    assert(ctx); tick_count+=us;
}
static int reset(void *ctx,unsigned gpio,unsigned high)
{
    if (reset_fault) {
        assert(ctx && gpio==161);
        last_level=high;
        return ++reset_attempts==reset_fault ? -5 : 0;
    }
    assert(ctx && gpio==161 && high==(resets%2));
    if (high) assert(tick_count>=3000);
    ++resets; return 0;
}

static int irq_gate(void *ctx,unsigned intid,unsigned pin,unsigned enable)
{
    assert(ctx && intid==240 && intid!=LAPIS_SPI_GIC+32 && pin==162);
    if (enable) {
        assert(!armed);
        armed=1; armed_at=frames;
        arm_count++;
        if (bad_arm) return -5;
    } else {
        assert(armed); armed=0; disarm_count++;
    }
    return 0;
}

static int report(void *ctx,const uint8_t *data,unsigned len)
{
    assert(ctx && data);
    if (bad_report) return -5;
    if (len==TB710FU_HID_TOUCH_BYTES) {
        assert(data[0]==TB710FU_HID_TOUCH_REPORT_ID);
        if (!armed) assert(data[61]==1 && data[1]==2 && data[2]==1);
        accepted_fingers++;
    } else {
        assert(len==TB710FU_HID_PEN_BYTES && data[0]==TB710FU_HID_PEN_REPORT_ID);
        accepted_pen++;
    }
    return 0;
}

static void lifecycle(struct sim *sim,struct geni_spi *spi,struct lapis_se se,const uint8_t *data)
{
    struct lapis_input in={.spi=spi,.se=se,.firmware=data,.bytes=245760,.sink=sim,
                           .gate=irq_gate,.report=report};
    managed=1;
    unsigned before=writes;
    assert(!lapis_input_notify(&in,0,0,0,0) && !lapis_input_notify(&in,1,0,0,120));
    assert(!lapis_input_notify(&in,1,1,1,120));
    assert(!armed && writes==before && lapis_input_event(&in)==TB710FU_NVT_ERR_STATE);
    memset(event,0,sizeof(event));
    event[0]=9; event[64]=247; event[65]=255; event[78]=1;
    assert(!lapis_input_notify(&in,1,1,0,120));
    assert(armed && in.running && in.touch.pen_enabled && in.touch.events.down==1);
    assert(accepted_fingers==1 && accepted_pen==1 && frames==armed_at+1);
    before=writes;
    assert(!lapis_input_notify(&in,1,1,0,120) && writes==before);
    event[64]^=1;
    assert(!lapis_input_event(&in) && accepted_fingers==1 && accepted_pen==2);
    event[64]^=1;
    assert(!lapis_input_notify(&in,1,1,1,120));
    assert(!armed && !in.running && accepted_fingers==2 && !in.touch.events.down && sleep_count==1);
    assert(!lapis_input_notify(&in,1,1,1,120) && sleep_count==1);
    before=frames;
    assert(lapis_input_event(&in)==TB710FU_NVT_ERR_STATE && before==frames);
    assert(!lapis_input_notify(&in,0,1,0,120) && !armed);
    assert(!lapis_input_notify(&in,1,1,0,120) && armed && arm_count==2);
    before=boot;
    assert(!lapis_input_notify(&in,1,1,0,144) && boot==before+1 && arm_count==3);
    memset(event,0xfd,6);
    before=boot;
    for (unsigned i=0;i<10;i++) assert(!lapis_input_event(&in) && in.running && in.reloads==0);
    assert(!lapis_input_event(&in) && armed && in.running && in.reloads==1 && boot==before+1);
    memset(event,0,6);
    event[64]=0;
    assert(!lapis_input_event(&in) && in.touch.events.watchdog==0);
    assert(!lapis_input_stop(&in) && !lapis_input_stop(&in) && arm_count==disarm_count);
    bad_arm=1; before=frames;
    assert(lapis_input_notify(&in,1,1,0,120)<0 && !armed && !in.running && frames==before+1);
    bad_arm=0; bad_report=1;
    assert(lapis_input_notify(&in,1,1,0,120)<0 && !armed && !in.running);
    bad_report=0; before=writes;
    assert(lapis_input_notify(&in,1,1,0,99)<0 && !armed && writes==before);
    assert(!lapis_input_notify(&in,1,1,0,0) && armed && in.running);
    before=writes;
    assert(!lapis_input_notify(&in,1,0,1,0) && !armed && arm_count==disarm_count);
    assert(writes==before && sleep_count==1);
    in.bytes--;
    assert(lapis_input_notify(&in,1,1,0,120)<0 && !armed);
    printf("PASS: GPIO162 INTID 240, first pending frame, both resume orders, suspend, 120/144 Hz reload, watchdog, IRQ rollback, HID sink failure, %u arm/disarm pairs\n",arm_count);
}

void test_spi(uint8_t *data)
{
    struct sim sim;
    struct geni_spi spi;
    struct lapis_touch t={0};
    struct tb710fu_nvt_dl_diag diag={0};
    struct lapis_reports r;
    struct lapis_se se = {0xa90000,0xac0000,0,19200000,0,1,&sim,reset};
    make(&sim,&spi); spi.se.delay_us=elapsed;
    assert(lapis_touch_start(&t,&spi,&se,data,245760,&diag)<0 && !writes && !resets);
    se.clock_running=1;
    se.base=0xa9c000;
    assert(lapis_touch_start(&t,&spi,&se,data,245760,&diag)<0 && !writes && !resets);
    se.base=0xa90000; se.panel_ready=0;
    assert(lapis_touch_start(&t,&spi,&se,data,245760,&diag)<0 && !writes && !resets);
    se.panel_ready=1; sim.if_disable=1;
    assert(lapis_touch_start(&t,&spi,&se,data,245760,&diag)==GENI_ERR_NOTSUP && !resets);
    sim.if_disable=0;
    for (reset_fault=1;reset_fault<=2;reset_fault++) {
        reset_attempts=last_level=0;
        assert(lapis_touch_start(&t,&spi,&se,data,245760,&diag)==TB710FU_NVT_ERR_BUS);
        assert(last_level==1 && reset_attempts==reset_fault+1 && !t.active && !writes);
    }
    reset_fault=0;
    assert(!lapis_touch_start(&t,&spi,&se,data,245760,&diag));
    assert(t.active && !t.pen_enabled && t.events.protocol==0xf1 && t.fw.pid==0x5260);
    assert(t.chip.cascade && t.chip.is_e && frames==1 && resets==2 && first==2);
    assert(diag.partitions==16 && diag.event_buf==0x125800 && diag.attempt==1 && diag.cascade_2nd_header);
    assert(arm==1 && boot==1 && complete==1 && sim.max_txn<=DEPTH);
    assert(spi.cur_speed_hz==9600000 && spi.cur_bpw==8 && !spi.last_mode && !spi.last_cs);
    assert(!memcmp(ram,data+0x200,0x1e400) && !memcmp(ram+0x100000,data+0x22000,0x141d0));
    assert(!memcmp(ram+0x1141d0,data,0x100) && !memcmp(ram+0x1142d0,data+0x100,0x100));
    assert(!lapis_touch_enable_pen(&t) && t.pen_enabled && ack==2);
    event[0]=9; event[64]=247; event[65]=255; event[78]=1;
    assert(!lapis_touch_read(&t,&r) && frames==2 && (r.flags&LAPIS_TOUCH) && t.events.down==1);
    memset(event,0xfd,6);
    for(unsigned i=0;i<11;i++) assert(!lapis_touch_read(&t,&r));
    assert((r.flags&LAPIS_RELOAD) && !t.active && !t.events.down);
    assert(lapis_touch_read(&t,&r)==TB710FU_NVT_ERR_STATE);
    lifecycle(&sim,&spi,se,data);
    unsigned before=writes;
    assert(tb710fu_nvt_download_firmware(&t.chip,data,245759,&diag)==TB710FU_NVT_ERR_FW);
    data[245759]^=1;
    assert(tb710fu_nvt_download_firmware(&t.chip,data,245760,&diag)==TB710FU_NVT_ERR_FW);
    data[245759]^=1;
    // The inclusive last byte would run off the end. Do not truncate the write.
    data[0x1f8]=0x01; data[0x1f9]=0xbf; data[0x1fa]=3;
    assert(tb710fu_nvt_download_firmware(&t.chip,data,245760,&diag)==TB710FU_NVT_ERR_FW && writes==before);
    printf("PASS: GENI FIFO + 245760-byte Lapis firmware, 16 partitions, %u transfers with payload, 122-byte wire events\n",writes);
}
