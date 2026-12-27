// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "LapisPower.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <array>
#include <cstdint>

struct Feed {
    std::array<unsigned,5> offsets{{0x77008,0x9e004,0x77024,0x77018,0x770e4}};
    std::array<uint32_t,5> values{{0x10000,0x10000,0x80000003,1,3}};
    uint32_t cap=0x4100001f,mode=0,qualified=0;
    unsigned hci=0,waits=0,samples=0,changing=0,late=0,readcfg=0,capreads=0;
    bool drift=false;
    const char *reason=nullptr;
    bool run(){
        auto gcc=[&](unsigned offset){
            if(offset==offsets[0]) ++samples;
            for(unsigned i=0;i<offsets.size();++i) if(offset==offsets[i]){
                if(i==4 && late>waits) return 0u;
                if(i==0 && drift && !(samples&1u)) return 0u;
                return values[i];
            }
            assert(false);return 0u;
        };
        auto pause=[&](unsigned us){assert(us==10);++waits;};
        auto host=[&](unsigned offset){
            ++hci;
            if(!offset) {++capreads;return (changing==1 && capreads==2)?cap^1:cap;}
            assert(offset==0x300 && (cap&0x40000000));
            ++readcfg;
            return (changing==2 && readcfg==2)?mode^1:mode;
        };
        return lapis::qualifyUfs(gcc,pause,host,qualified,&reason);
    }
};

int main(){
    unsigned bad=0,good=0;
    for(unsigned mask=0;mask<32;++mask) {
        Feed f;
        for(unsigned j=0;j<5;++j) if(mask&(1u<<j)) f.values[j]=0;
        assert(f.run()==!mask);
        if(mask){assert(!f.hci && f.waits==200 && std::strstr(f.reason,"clock"));++bad;}
        else{assert(f.waits==1 && f.readcfg==2 && f.hci==4);++good;}
    }
    for(unsigned i=0;i<5;++i) for(uint32_t value:{0xffffffffu,0x80000000u,0x80000001u,0x18000u,0x8000u,2u}){
        Feed f;f.values[i]=value;
        assert(!f.run() && !f.hci && f.waits==200);++bad;
    }
    for(unsigned mask=0;mask<8;++mask){
        Feed f;
        for(unsigned j=0;j<3;++j) f.values[2+j]=(mask&(1u<<j))?0x80000003u:1;
        assert(f.run() && f.hci==4);++good;
    }
    for(unsigned n=0;n<=201;++n){
        Feed f;f.late=n;
        assert(f.run()==(n<=199));
        if(n<=199){assert(f.waits==n+1 && f.hci==4);++good;}
        else{assert(!f.hci && f.waits==200);++bad;}
    }
    {Feed f; f.drift=true;assert(!f.run() && !f.hci);++bad;}
    {Feed f; f.cap=0x0100001f;assert(f.run() && !f.readcfg && f.hci==2);++good;}
    for(uint32_t cap:{0u,0xffffffffu}){Feed f;f.cap=cap;assert(!f.run() && f.hci==1);++bad;}
    for(uint32_t mode:{1u,3u,0x80000001u,0xffffffffu}){
        Feed f;f.mode=mode;assert(!f.run() && std::strstr(f.reason,"queue"));++bad;
    }
    for(unsigned i:{1u,2u}){ Feed f;f.changing=i;assert(!f.run());++bad; }
    // Recheck on takeover. Simulate loss of either supply after DMA allocation.
    for(unsigned i=0;i<5;++i){
        Feed f; assert(f.run());
        f.hci=0; f.values[i]=0;
        assert(!f.run() && !f.hci);++bad;
    }
    for(unsigned bit=0;bit<32;++bit){
        Feed f;assert(f.run() && f.qualified==f.cap);
        f.cap^=1u<<bit;
        assert(!f.run() && f.qualified==0x4100001f && std::strstr(f.reason,"queue"));++bad;
    }
    {Feed f;assert(f.run()); f.mode=1;assert(!f.run());++bad;}
    {Feed f;assert(f.run()); f.cap=1;assert(!f.run());++bad;}
    {Feed f;assert(f.run() && f.run() && f.hci==8);++good;}
    std::printf("PASS UFS qualification: %u valid, %u refused, no HCI reads when power fails\n",good,bad);
}
