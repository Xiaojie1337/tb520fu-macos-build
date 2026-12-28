// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Keep a single owner of the visible EFI range for both console and display.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOService.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/c++/OSString.h>
#include <libkern/libkern.h>
#include <pexpert/pexpert.h>
#include "LapisBoard.h"

extern "C" bool native_tb520fu_queue_display(IOService *);

namespace {
static unsigned gState;
static IOService *gProvider;

static IOService *publishConsole(IOService *resources, const PE_Video &video)
{
    if (!resources || video.v_depth != 32 || video.v_rotate ||
        video.v_width != LAPIS_WIDTH || video.v_height != LAPIS_HEIGHT ||
        video.v_rowBytes != LAPIS_ROW_BYTES ||
        strncmp(video.v_pixelFormat, "BBBBBBBBGGGGGGGGRRRRRRRR", sizeof(video.v_pixelFormat)))
        return nullptr;
    const lapis_gop handoff = {
        video.v_baseAddr, video.v_length ? video.v_length : static_cast<uint64_t>(LAPIS_FRAME_BYTES),
        LAPIS_WIDTH, LAPIS_HEIGHT, LAPIS_ROW_BYTES, LAPIS_GOP_BGRX
    };
    uint64_t bytes = 0;
    if (!lapis_gop_size(&handoff, &bytes) || bytes != LAPIS_FRAME_BYTES)
        return nullptr;
    IODeviceMemory *memory = IODeviceMemory::withRange(handoff.phys, bytes);
    if (!memory) return nullptr;
    OSArray *ranges = OSArray::withCapacity(1);
    const bool valid = ranges && ranges->setObject(memory);
    memory->release();
    if (!valid) {
        if (ranges) ranges->release();
        return nullptr;
    }
    OSObject *nub=OSMetaClass::allocClassWithName("AppleARMIODevice");
    IOService *provider=OSDynamicCast(IOService,nub);
    if (!provider) {
        OSSafeReleaseNULL(nub);
        provider=new IOService;
    }
    if (!provider || !provider->init()) {
        if (provider) provider->release();
        ranges->release();
        return nullptr;
    }
    provider->setName("TB520FUGopProvider");
    provider->setDeviceMemory(ranges);
    ranges->release();
    uint32_t dpi = 273;
    if (!provider->getDeviceMemoryWithIndex(0) ||
        provider->getDeviceMemoryWithIndex(0)->getLength()!=bytes ||
        !provider->setProperty("dot-pitch", &dpi, sizeof(dpi)) ||
        !provider->setProperty("width", handoff.width, 32) ||
        !provider->setProperty("height", handoff.height, 32) ||
        !provider->setProperty("row-bytes", handoff.stride, 32) ||
        !provider->setProperty("pixel-format","BGRX8888") ||
        !provider->setProperty("kUSBContainerID",LAPIS_DISPLAY_CONTAINER) ||
        !provider->setProperty("displayUUID",LAPIS_DISPLAY_CONTAINER) ||
        !provider->attach(resources)) {
        provider->release();
        return nullptr;
    }
    if (!provider->start(resources)) {
        provider->detach(resources);
        provider->release();
        return nullptr;
    }
    // A dedicated AppleARMIODevice needs no competing driver match. The
    // early IOService fallback remains a discoverable console provider.
    if (!provider->metaCast("AppleARMIODevice")) provider->registerService();
    return provider;
}
}

extern "C" bool native_tb520fu_gop_ready(void)
{
    return __atomic_load_n(&gState,__ATOMIC_ACQUIRE)==2;
}

extern "C" void native_tb520fu_gop_display_start(void)
{
    unsigned expected = 0;
    if (!__atomic_compare_exchange_n(&gState, &expected, 1u, false, __ATOMIC_ACQ_REL,
                                     __ATOMIC_ACQUIRE)) return;
    PE_Video v = {};
    if (!PE_current_console(&v))
        gProvider = publishConsole(IOService::getResourceService(), v);
    const bool ready = gProvider != nullptr;
    __atomic_store_n(&gState, ready ? 2u : 0u, __ATOMIC_RELEASE);
    if (ready) {
        IOLog("TB520FU: registered 2944x1840 EFI console, stride 11776\n");
        if (v.v_display==1 && gProvider->metaCast("AppleARMIODevice") &&
            native_tb520fu_queue_display(gProvider))
            IOLog("TB520FU: queued firmware display worker\n");
    } else
        IOLog("TB520FU: EFI console handoff unavailable, preserving PE state\n");
}

// DriverKit LOCAL calls stop at this service. Never pass a caller-controlled
// name or dictionary to IOService::callPlatformFunction's untyped void* ABI.
// The mode is latched before publication. Both wait modes complete synchronously.
extern "C" IOReturn native_tb520fu_platform_call(IOService *service, OSString *name,
    bool, OSDictionary *input, OSDictionary **output)
{
    if (!output) return kIOReturnBadArgument;
    *output=nullptr;
    if (!service || !name || !name->getLength()) return kIOReturnBadArgument;
    if (!native_tb520fu_gop_ready() || service!=gProvider ||
        !name->isEqualTo("TB520FUGetDisplayGeometry")) return kIOReturnUnsupported;
    if (input && input->getCount()) return kIOReturnBadArgument;
    if (service->isInactive()) return kIOReturnOffline;
    OSDictionary *reply=OSDictionary::withCapacity(4);
    if (!reply) return kIOReturnNoMemory;
    const char *keys[]={"width","height","row-bytes","pixel-format"};
    const uint32_t expected[]={LAPIS_WIDTH,LAPIS_HEIGHT,LAPIS_ROW_BYTES};
    for (unsigned i=0;i<4;++i) {
        OSObject *value=service->copyProperty(keys[i]);
        bool valid=false;
        if (i<3) {
            OSNumber *number=OSDynamicCast(OSNumber,value);
            valid=number && number->unsigned64BitValue()==expected[i];
        } else {
            OSString *format=OSDynamicCast(OSString,value);
            valid=format && format->isEqualTo("BGRX8888");
        }
        const bool added=valid && reply->setObject(keys[i],value);
        if (value) value->release();
        if (!added) {
            reply->release();
            return valid ? kIOReturnNoMemory : kIOReturnNotReady;
        }
    }
    *output=reply;
    return kIOReturnSuccess;
}
