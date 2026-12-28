// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Upstream-Ref: UniXNU/GopFramebuffer@b0d812d578efa2acb005b66f73168891719af09a
#pragma once
#include "LapisBoard.h"
#include "GopDisplayLayout.h"
#include <string.h>

// A single software refresh interval for the firmware mode. No DSI writes.
enum { LAPIS_DISPLAY_HZ=60, LAPIS_DPI=273, LAPIS_EDID_SIZE=256 };

static inline bool lapisPlane(uint32_t width,uint32_t height,uint32_t format,
    uint32_t planes,uint64_t base,uint64_t stride,uint64_t length,uint64_t *span)
{
    const bool half = format==0x52476841 && !planes;
    const bool bgra = format==0x42475241 && !planes;
    const bool packed = format==0x26424741 && planes<=1;
    const uint32_t bytes = half ? 8u : 4u;
    uint64_t available=0;
    if (!span || width!=LAPIS_WIDTH || height!=LAPIS_HEIGHT ||
        (!half && !bgra && !packed) || (!planes && base) ||
        ((base|stride)&(bytes-1)) || stride<uint64_t(width)*bytes ||
        !tb710fu_gop_plane_span(base,stride,height,length,nullptr,&available) ||
        stride*height>UINT32_MAX) return false;
    *span=stride*height;
    return *span<=available;
}

static inline bool lapisDisplayEDID(const uint8_t *edid,size_t size,const uint8_t *uuid)
{
    static const uint8_t header[]={0,255,255,255,255,255,255,0};
    if (!edid || !uuid || size!=LAPIS_EDID_SIZE || memcmp(edid,header,8) ||
        edid[126]!=1 || edid[128]!=0x70 || edid[129]!=0x20 ||
        edid[130]!=19 || edid[133]!=0x29 || edid[134] || edid[135]!=16 ||
        memcmp(edid+136,uuid,16)) return false;
    unsigned a=0,b=0,c=0;
    for (unsigned i=0;i<128;i++) { a+=edid[i]; b+=edid[128+i]; }
    for (unsigned i=129;i<=152;i++) c+=edid[i];
    const auto d=edid+54;
    const unsigned w=d[2]+((d[4]>>4)<<8), h=d[5]+((d[7]>>4)<<8);
    const unsigned hb=d[3]+((d[4]&15)<<8), vb=d[6]+((d[7]&15)<<8);
    const unsigned mw=d[12]+((d[14]>>4)<<8), mh=d[13]+((d[14]&15)<<8);
    return !((a|b|c)&255) && w==LAPIS_WIDTH && h==LAPIS_HEIGHT && hb==160 && vb==23 &&
        mw==(w*254u+5*LAPIS_DPI)/(10*LAPIS_DPI) &&
        mh==(h*254u+5*LAPIS_DPI)/(10*LAPIS_DPI) &&
        unsigned(d[0]+256*d[1])==(w+hb)*(h+vb)*LAPIS_DISPLAY_HZ/10000;
}

// Reserve the first empty entry for each accepted request until it completes.
// Reject queuing beyond capacity instead of forgetting the pending head.
template<class T,size_t N>
static inline bool lapisEnqueue(T *(&items)[N],T *request)
{
    if (!request) return false;
    size_t empty=N;
    for (size_t i=0;i<N;++i) {
        if (items[i]==request) return true;
        if (!items[i] && empty==N) empty=i;
    }
    if (empty==N) return false;
    items[empty]=request;
    return true;
}
