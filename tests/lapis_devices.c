// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "LapisTouch.h"
#include "LapisBoard.h"
#include "GopDisplayTiming.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void set16(uint8_t *p, unsigned v) { p[0] = v >> 8; p[1] = v; }
static unsigned le16(const uint8_t *p) { return p[0] + 256u*p[1]; }
static void checksum(uint8_t *p, size_t n)
{
    unsigned v = 0;
    for (size_t i=0; i+1<n; ++i) v -= p[i];
    p[n-1] = (uint8_t)v;
}
static void frame(uint8_t *p)
{
    checksum(p,65);
    checksum(p+65,14);
}
static void packed(uint8_t *p, unsigned x, unsigned y)
{
    assert(x<=4095 && y<=4095);
    p[0]=9; p[1]=x>>4; p[2]=y>>4; p[3]=(uint8_t)((x<<4)|(y&15));
    p[4]=4;
    frame(p);
}

static void test_legacy(void)
{
    struct lapis_events s={0};
    struct lapis_reports r;
    uint8_t p[120]={0};
    p[65]=1; set16(p+70,12);
    packed(p,0x326,0x547);
    assert(p[1]==0x32 && p[2]==0x54 && p[3]==0x67);
    // Unknown, swapped, F1 and 12-bit saturation limits are not proof of
    // this panel's pixel geometry. The pen remains independently usable.
    const uint16_t invalid[][2]={{0,0},{1840,0},{0,2944},{2944,1840},{18400,29440},{4095,4095}};
    for (unsigned i=0;i<sizeof(invalid)/sizeof(*invalid);++i) {
        s.abs_x_max=invalid[i][0]; s.abs_y_max=invalid[i][1];
        assert(!lapis_decode(&s,p,sizeof(p),&r) && r.flags==(LAPIS_TOUCH_BAD|LAPIS_PEN));
        assert(!s.down && s.pen_in_range && le16(r.pen+6)==12);
    }
    s.abs_x_max=1840; s.abs_y_max=2944;
    for (unsigned i=0;i<=4095;++i) {
        for(unsigned axis=0;axis<2;++axis) {
            unsigned x=axis?0:i, y=axis?i:0;
            packed(p,x,y);
            struct lapis_events old=s;
            assert(!lapis_decode(&s,p,sizeof(p),&r) && (r.flags&LAPIS_PEN));
            if (x>1840 || y>2944) {
                assert((r.flags&LAPIS_TOUCH_BAD) && !memcmp(&old,&s,sizeof(s)));
            } else {
                assert((r.flags&LAPIS_TOUCH) && s.down==1);
                assert(s.slots[0].x==(y==2944?2943:y) && s.slots[0].y==(x==1840?0:1839-x));
            }
        }
    }
    puts("PASS: 8192 legacy coordinates, 6 unknown ranges rejected, independent pen reports");
}
static void test_events(void)
{
    test_legacy();
    struct lapis_events s = {.protocol=0xf1};
    struct lapis_reports r;
    uint8_t p[120] = {0};
    assert(lapis_decode(&s,p,119,&r) == TB710FU_NVT_ERR_PARAM);
    assert(lapis_decode(&s,p,121,&r) == TB710FU_NVT_ERR_PARAM);
    for (unsigned n=0;n<10;n++) {
        uint8_t *q = p+6*n;
        q[0] = ((n+1)<<3) | (1+(n%2));
        set16(q+1,n ? 18400 : 0); set16(q+3,n ? 0 : 29440); q[5] = n;
    }
    p[65] = 1; set16(p+66,0); set16(p+68,29439); set16(p+70,6000);
    p[72] = 128; p[73] = 127; p[76] = 255;
    frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags==(LAPIS_TOUCH|LAPIS_PEN));
    assert(r.touch[0]==3 && r.touch[61]==10 && r.touch[1]==3 && r.touch[2]==1 && s.down==1023);
    assert(le16(r.touch+3)==32767 && le16(r.touch+5)==32767 && le16(r.touch+9)==0 && le16(r.touch+11)==0);
    assert(s.slots[0].width==1 && s.slots[8].width==8 && s.slots[9].y==0);
    assert(r.pen[0]==4 && r.pen[1]==23 && le16(r.pen+2)==29439 && le16(r.pen+4)==18399);
    assert(le16(r.pen+6)==4095 && r.pen[8]==60 && r.pen[9]==60);
    set16(p+70,0); set16(p+74,1); p[76]=0; frame(p); p[64]^=1;
    assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags==(LAPIS_TOUCH_BAD|LAPIS_PEN));
    assert(s.down==1023 && r.pen[1]==16 && s.pen_in_range);
    memset(p,0,65); p[78]^=1;
    assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags==(LAPIS_TOUCH|LAPIS_PEN_BAD));
    assert(!s.down && r.touch[61]==10 && r.touch[1]==2 && r.touch[2]==1 && le16(r.touch+3)==32767);
    assert(!lapis_decode(&s,p,sizeof p,&r) && !r.touch[61]);
    set16(p+66,18400); frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags & LAPIS_PEN_BAD));
    set16(p+66,5); set16(p+68,29440); frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags & LAPIS_PEN_BAD));
    for (unsigned i=0; i<3; ++i) {
        p[65] = (uint8_t[]){0xf1,0xf0,0xff}[i]; frame(p);
        assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags & LAPIS_PEN) && !r.pen[1] && !s.pen_in_range);
    }
    p[65]=0x09; frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags & LAPIS_PEN_BAD));
    p[0]=9; p[6]=10; frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags & LAPIS_TOUCH_BAD) && !s.down);
    p[6]=0; set16(p+1,18401); frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags & LAPIS_TOUCH_BAD));
    s.protocol = 0; s.abs_x_max=1840; s.abs_y_max=2944;
    p[1]=0x32; p[2]=0x54; p[3]=0x67; p[4]=4; frame(p);
    assert(!lapis_decode(&s,p,sizeof p,&r) && s.slots[0].x==0x547 &&
           s.slots[0].y==1839-0x326 && s.slots[0].width==4);
    p[0]=30<<3; p[1]=5;
    for (unsigned i=1;i<=3;i++) {
        p[2]=i%3; frame(p);
        assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags==LAPIS_STATUS && s.down==1 && s.stylus==i%3);
    }
    memset(p,0x77,6);
    assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags==LAPIS_BOOT);
    memset(p,0xfe,6); p[0]=0xfd;
    for(unsigned i=0;i<10;i++)
        assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags==LAPIS_WATCHDOG && s.down==1);
    assert(!lapis_decode(&s,p,sizeof p,&r) && (r.flags&LAPIS_RELOAD) && !s.down && !s.watchdog);
    assert(r.touch[1]==2 && !r.pen[1]);
    s.protocol=0xf1;
    for (unsigned i=0;i<=29440;++i) {
        memset(p,0,65); p[0]=0x09; set16(p+1,i%18401); set16(p+3,i); frame(p);
        assert(!lapis_decode(&s,p,sizeof p,&r) && r.flags & LAPIS_TOUCH);
        assert(s.slots[0].x==(i==29440?2943:i/10) && s.slots[0].y<=1839);
        assert(le16(r.touch+3)<=32767 && le16(r.touch+5)<=32767);
    }
    puts("PASS: NT36532E contacts, 29441 coordinates, independent checksums, releases, pen, status and watchdog");
}

static void test_board(void)
{
    struct lapis_cpu cpus[8];
    unsigned regs[8], domains[]={0,0,3,3,3,1,1,2}, slots[]={0,1,0,1,2,0,1,0};
    for(unsigned i=0;i<8;i++) regs[i]=i<<8;
    assert(lapis_map_cpus(regs,8,cpus));
    for(unsigned i=0;i<8;i++) {
        assert(cpus[i].domain==domains[i] && cpus[i].slot==slots[i]);
        assert(cpus[i].epss==0x17d91000+0x1000*domains[i]);
    }
    assert(!lapis_map_cpus(regs,6,cpus));
    regs[2]=0x400; assert(!lapis_map_cpus(regs,8,cpus));
    regs[2]=0x201; assert(!lapis_map_cpus(regs,8,cpus));
    regs[2]=0x800; assert(!lapis_map_cpus(regs,8,cpus));
    regs[2]=0x700; regs[7]=0x200;
    assert(lapis_map_cpus(regs,8,cpus) && cpus[2].domain==2 && cpus[7].domain==3);
    struct lapis_gop g = {0xd5100000,0x2b00000,2944,1840,11776,1};
    uint64_t v=0;
    assert(lapis_gop_size(&g,&v) && v==21667840);
    g.size=v-1; assert(!lapis_gop_size(&g,&v));
    g.size=v; g.stride=12800; assert(!lapis_gop_size(&g,&v));
    g.stride=11776; g.width=3200; assert(!lapis_gop_size(&g,&v));
    g.width=2944; g.phys++; assert(!lapis_gop_size(&g,&v)); g.phys--;
    g.format=0; assert(!lapis_gop_size(&g,&v)); g.format=1;
    uint32_t *fb = calloc(1,v+4), pix[]={0x112233,0x445566,0x778899,0xabcdef};
    assert(fb); fb[v/4]=0x12345678;
    assert(!lapis_gop_blit(&g,fb,pix,16,8,2943,1839,2,2));
    assert(!lapis_gop_blit(&g,fb,pix,15,8,2942,1838,2,2));
    assert(!lapis_gop_blit(&g,fb,pix,16,8,~0u,0,2,2));
    assert(lapis_gop_blit(&g,fb,pix,16,8,2942,1838,2,2));
    assert(fb[v/4-1]==pix[3] && fb[v/4-1-2944]==pix[1] && fb[v/4]==0x12345678);
    free(fb);
    assert(!lapis_mode_for_rate(75));
    for (unsigned i=0;i<5;i++) {
        const struct lapis_mode *m=lapis_mode_for_rate((unsigned[]){30,60,90,120,144}[i]);
        assert(m && (m->htotal*m->vtotal*m->rate+500)/1000==m->clock_khz);
        uint64_t step = 19200000/m->rate;
        Tb710fuPeriodEstimator est={0};
        for(unsigned j=1;j<=64;j++)
            assert(tb710fu_period_observe(&est,(j+1)*step,j*step,step)==(j==64));
        assert(est.measured==step);
    }
    puts("PASS: 8 CPU EPSS mapping, GOP bounds and five mode clocks");
}

static uint8_t *load_file(const char *path, size_t size)
{
    FILE *f=fopen(path,"rb"); assert(f);
    uint8_t *p=malloc(size);
    assert(p && fread(p,1,size,f)==size && fgetc(f)==EOF);
    fclose(f);
    return p;
}
static void test_audio(const char *file)
{
    uint8_t *p=load_file(file,5216);
    Tb710fuAcf acf;
    assert(lapis_amp_profiles(&acf,p,5216));
    unsigned channels[]={0,4,2,1,3,5};
    for(unsigned i=0;i<6;i++) {
        const struct lapis_amp *amp=lapis_amp_by_address(i>=3 ? LAPIS_I2C7:LAPIS_I2C6,0x34+i%3);
        assert(amp && amp->channel==channels[i] && amp->reset==(i>=3?28:128));
        for(unsigned j=0;j<2;j++) {
            const Tb710fuAcfRecord *rec=tb710fu_acf_find(&acf,channels[i],j*10);
            uint16_t reg,val;
            assert(rec && rec->pairs==75);
            for (unsigned k=0;k<75;k++) assert(!tb710fu_acf_pair(&acf,rec,k,&reg,&val));
            assert(tb710fu_acf_pair(&acf,rec,75,&reg,&val));
        }
    }
    assert(!lapis_amp_by_address(LAPIS_I2C6,0x37) && !lapis_amp_by_address(LAPIS_I2C7,0x11));
    assert(!lapis_amp_by_address(LAPIS_UART10,0x34));
    assert(!lapis_amp_profiles(&acf,p,5215));
    p[80+0x14]=6; assert(!lapis_amp_profiles(&acf,p,5216));
    free(p);
    puts("PASS: six AW88461 on two buses, 12 real ACF profiles, 900 register pairs");
}
extern void test_spi(uint8_t *data);
int main(int argc, char **argv)
{
    assert(argc==3);
    test_board(); test_events(); test_audio(argv[1]);
    uint8_t *firmware=load_file(argv[2],245760);
    test_spi(firmware);
    free(firmware);
    return 0;
}
