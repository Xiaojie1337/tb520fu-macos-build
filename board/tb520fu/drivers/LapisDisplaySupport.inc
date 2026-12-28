// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// No panel, DPU or backlight control. One physical EFI range, rechecked for
// each swap. No frame contents, user addresses or task identifiers logged.
#include "LapisDisplay.h"

extern "C" bool native_legacy_gop_mapping_observed(IOService *display,IOMemoryMap *map,
    uint32_t width,uint32_t height)
{
    PE_Video v={};
    return display && !display->isInactive() && map && map->getVirtualAddress() &&
        map->getPhysicalAddress()==LAPIS_GOP_BASE && map->getLength()==LAPIS_FRAME_BYTES &&
        width==LAPIS_WIDTH && height==LAPIS_HEIGHT &&
        !PE_current_console(&v) && !v.v_rotate && v.v_depth==32 && v.v_display==1 &&
        v.v_width==width && v.v_height==height && v.v_rowBytes==LAPIS_ROW_BYTES &&
        v.v_baseAddr==LAPIS_GOP_BASE && (!v.v_length || v.v_length>=LAPIS_FRAME_BYTES) &&
        !strncmp(v.v_pixelFormat,"BBBBBBBBGGGGGGGGRRRRRRRR",sizeof(v.v_pixelFormat));
}

namespace {
struct DisplayStats {
    unsigned registered,clients,clientFailures,validated,rejected,lastRejection;
    unsigned transfers,failed,retired,pmEvent,pmOrdinal,requested,applied;
    IOReturn pmResult;
    int requestResult;
};
DisplayStats stats;
}

extern "C" void native_legacy_registration_observed(IOService *service)
{
    __atomic_store_n(&stats.registered,service && !service->isInactive(),__ATOMIC_RELEASE);
}
extern "C" void native_legacy_client_enter(task_t,uint32_t)
{
    __atomic_add_fetch(&stats.clients,1,__ATOMIC_RELAXED);
}
extern "C" void native_legacy_client_observed(IOReturn rc, IOUserClient *client)
{
    if (rc!=kIOReturnSuccess || !client)
        __atomic_add_fetch(&stats.clientFailures,1,__ATOMIC_RELAXED);
}
extern "C" void native_legacy_swap_validation_observed(bool accepted,unsigned reason,const void *,const void *)
{
    __atomic_add_fetch(accepted?&stats.validated:&stats.rejected,1,__ATOMIC_RELAXED);
    if (!accepted) __atomic_store_n(&stats.lastRejection,reason,__ATOMIC_RELAXED);
}
extern "C" void native_legacy_transfer_observed(IOReturn rc,const void *request,uint64_t bytes)
{
    const bool ok=request && rc==kIOReturnSuccess && bytes==LAPIS_FRAME_BYTES;
    __atomic_add_fetch(ok?&stats.transfers:&stats.failed,1,__ATOMIC_RELAXED);
}
extern "C" void native_legacy_retirement_observed(IOService *display)
{
    if (display) __atomic_add_fetch(&stats.retired,1,__ATOMIC_RELAXED);
}
extern "C" void native_legacy_pm_observed(unsigned event,IOReturn status,unsigned long ordinal)
{
    __atomic_store_n(&stats.pmOrdinal,unsigned(ordinal),__ATOMIC_RELAXED);
    __atomic_store_n(&stats.pmResult,status,__ATOMIC_RELAXED);
    __atomic_store_n(&stats.pmEvent,event,__ATOMIC_RELEASE);
}
extern "C" void native_legacy_api_power_observed(uint32_t skip,uint32_t powered,int status)
{
    if (!skip) __atomic_store_n(&stats.requested,powered,__ATOMIC_RELAXED);
    __atomic_store_n(&stats.requestResult,status,__ATOMIC_RELEASE);
}
extern "C" void native_legacy_power_transition(bool on)
{
    // The family has completed the requested logical power state. The
    // firmware owns the physical rails throughout the L1 profile.
    __atomic_store_n(&stats.applied,unsigned(on),__ATOMIC_RELEASE);
}
