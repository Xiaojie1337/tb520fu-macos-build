// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Included after the reviewed GopDisplayStart family binding in a private stage.
#include <kern/thread.h>
#include "LapisDisplay.h"

static bool lapisDisplayOptions()
{
    struct Option { const char *key; unsigned value; };
    const Option required[]={
        {"tb520fu-gop",1}, {"offline-legacy-gop",1}, {"offline-legacy-validate",1},
        {"offline-legacy-transfer",1}, {"offline-legacy-pm",1}, {"offline-legacy-phase",4},
        {"offline-legacy-register",1}, {"offline-legacy-cpu-present",1},
        {"vsync",LAPIS_DISPLAY_HZ}, {"vsync-fixed",1}, {"fb-half",2}
    };
    for (const auto &opt:required) {
        unsigned value=0;
        if (!PE_parse_boot_argn(opt.key,&value,sizeof(value)) || value!=opt.value) return false;
    }
    return true;
}

static bool lapisStartFramebuffer(IOService *provider)
{
    // Called at bsd_init from a separate worker. The main thread must reach
    // IOKitBSDInit before IOSurfaceRoot can publish itself.
    OSDictionary *query=IOService::resourceMatching("IOBSD");
    IOService *bsd=query ? IOService::waitForMatchingService(query,60000000000ULL) : nullptr;
    OSSafeReleaseNULL(query);
    if (!bsd) return false;
    bsd->release();
    if (!wait_for_surface_root() || provider->isInactive() || !lapisBindFramebuffer()) return false;

    IORegistryEntry *parent=IORegistryEntry::fromPath("/arm-io",gIODTPlane);
    if (!parent) return false;
    char type[]="display-subsystem";
    provider->setName("gop-display",gIODTPlane);
    const bool inTree=provider->setProperty("device_type",type,sizeof(type)) &&
                      provider->attachToParent(parent,gIODTPlane);
    if (!inTree) {
        parent->release();
        return false;
    }
    IOService *display=native_legacy_display_allocate();
    bool started=false;
    if (display && display->init() &&
        display->setProperty("IOClass","IOMobileFramebuffer") &&
        display->setProperty("IOMatchCategory","IOMobileFramebuffer") &&
        display->setProperty("IOProviderClass",provider->getMetaClass()->getClassName())) {
        display->setName("IOMobileFramebuffer");
        if (display->attach(provider)) {
            started=display->start(provider);
            if (started) display->registerService();
            else display->detach(provider);
        }
    }
    OSSafeReleaseNULL(display);
    if (!started) provider->detachFromParent(parent,gIODTPlane);
    parent->release();
    return started;
}

static void lapisDisplayWorker(void *arg,wait_result_t)
{
    IOService *provider=static_cast<IOService *>(arg);
    const bool live=lapisStartFramebuffer(provider);
    IOLog("TB520FU: IOMobileFramebuffer %s\n",live ? "registered" : "unavailable, keeping EFI console");
    provider->release();
    thread_terminate(current_thread());
}

extern "C" bool native_tb520fu_queue_display(IOService *provider)
{
    if (!provider || !provider->metaCast("AppleARMIODevice") || !lapisDisplayOptions() ||
        __atomic_exchange_n(&gGopStarted,1u,__ATOMIC_ACQ_REL)) return false;
    provider->retain();
    thread_t worker=nullptr;
    if (kernel_thread_start(lapisDisplayWorker,provider,&worker)!=KERN_SUCCESS) {
        provider->release();
        __atomic_store_n(&gGopStarted,0u,__ATOMIC_RELEASE);
        return false;
    }
    thread_deallocate(worker);
    return true;
}
