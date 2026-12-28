// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Optional PRC Tianma input. A missing or invalid local addon disables input.
// One worker serializes the SPI bus, HID reporting and power transitions.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOService.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOMessage.h>
#include <libkern/OSKextLib.h>
#include <libkern/c++/OSSymbol.h>
#include <kern/thread.h>
#include <kern/sched_prim.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include "LapisBus.h"
#include "LapisAddon.h"

extern kmod_info_t g_kernel_kmod_info;
extern "C" {
int native_ram_block_gpu_addon(const uint8_t **,uint64_t *);
bool native_tb520fu_gop_ready(void);
void lapis_hid_register(void) __asm__("__GLOBAL__sub_I_LapisHid.cpp");
size_t lapis_hid_source_size(void);
bool lapis_hid_publish(void);
IONotifier *lapis_hid_power(IOServiceInterestHandler);
void lapis_hid_stop(void);
int lapis_hid_report(void *,const uint8_t *,unsigned);
}
namespace {
struct Region {
    uint32_t start,size;
    IOMemoryMap *map;
    uintptr_t va;
};
struct Transport {
    Region regions[10];
    unsigned count,requested,asleep,restart,dying;
    IOLock *mutex;
    IONotifier *power;
    struct geni_spi spi;
    struct lapis_bus bus;
    struct lapis_input input;
};
static Transport device;
static_assert(unsigned(LAPIS_NVT_LENGTH)==unsigned(LAPIS_FIRMWARE_BYTES),"Tianma firmware length");

// libkern zlib needs explicit allocation callbacks. Keep lengths outside its workspace.
static voidpf allocZ(voidpf, uInt count, uInt size)
{
    const uint64_t bytes=uint64_t(count)*size;
    if (!bytes || bytes>1024*1024) return nullptr;
    auto *raw=static_cast<uint8_t *>(IOMallocZeroData(bytes+16));
    if (!raw) return nullptr;
    __builtin_memcpy(raw,&bytes,sizeof(bytes));
    return raw+16;
}
static void releaseZ(voidpf, voidpf p)
{
    if (!p) return;
    auto *raw=static_cast<uint8_t *>(p)-16;
    uint64_t bytes=0;
    __builtin_memcpy(&bytes,raw,sizeof(bytes));
    IOFreeData(raw,bytes+16);
}
static uint8_t *readFirmware()
{
    const uint8_t *addon=nullptr;
    uint64_t n=0;
    if (!native_ram_block_gpu_addon(&addon,&n)) return nullptr;
    auto *buffer=static_cast<uint8_t *>(IOMallocData(LAPIS_NVT_LENGTH));
    if (!buffer) return nullptr;
    if (lapis_load_touch_resource(addon,n,buffer,LAPIS_NVT_LENGTH,allocZ,releaseZ,nullptr))
        return buffer;
    IOFreeData(buffer,LAPIS_NVT_LENGTH);
    return nullptr;
}

static Region *map(uint32_t pa,uint32_t size)
{
    if (device.count>=sizeof(device.regions)/sizeof(device.regions[0])) return nullptr;
    IODeviceMemory *mem=IODeviceMemory::withRange(pa,size);
    if (!mem) return nullptr;
    IOMemoryMap *m=mem->map(kIOMapAnywhere | kIOMapInhibitCache);
    mem->release();
    if (!m || !m->getVirtualAddress() || m->getLength()!=size) {
        if (m) m->release();
        return nullptr;
    }
    Region *r=&device.regions[device.count++];
    *r={pa,size,m,static_cast<uintptr_t>(m->getVirtualAddress())};
    return r;
}

static uint32_t readReg(void *ctx,uint32_t offset)
{
    auto *r=static_cast<Region *>(ctx);
    if (!r || (offset&3u) || offset>=r->size) return UINT32_MAX;
    uint32_t v=*reinterpret_cast<volatile uint32_t *>(r->va+offset);
    __asm__ volatile("dmb oshld" ::: "memory");
    return v;
}
static void writeReg(void *ctx,uint32_t offset,uint32_t v)
{
    auto *r=static_cast<Region *>(ctx);
    if (!r || (offset&3u) || offset>=r->size) panic("TB520FU invalid SE4 register write");
    *reinterpret_cast<volatile uint32_t *>(r->va+offset)=v;
    __asm__ volatile("dsb oshst" ::: "memory");
}
static void delay(void *,unsigned us)
{
    if (us>=1000) IOSleep(us/1000);
    if (us%1000) IODelay(us%1000);
}
static Region *find(uint32_t pa)
{
    for (unsigned i=0;i<device.count;i++) {
        Region *r=device.regions+i;
        if (pa>=r->start && pa-r->start<r->size) return r;
    }
    return nullptr;
}
static uint32_t pinRead(void *,uint32_t pa)
{
    Region *r=find(pa);
    return r ? readReg(r,pa-r->start) : UINT32_MAX;
}
static void pinWrite(void *,uint32_t pa,uint32_t v)
{
    if (!lapis_bus_write_allowed(pa)) panic("TB520FU invalid touch register role");
    Region *r=find(pa);
    if (!r) panic("TB520FU GPIO outside mapped windows");
    writeReg(r,pa-r->start,v);
}
static bool setup()
{
    Region *se=map(LAPIS_SPI_BASE,LAPIS_SPI_BYTES);
    Region *wrapper=map(LAPIS_WRAPPER_BASE,8192);
    if (!se || !wrapper || !map(LAPIS_VOTES&~4095u,4096) || !map(LAPIS_WRAP&~4095u,4096) ||
        !map(LAPIS_SE4&~4095u,4096) || !map(lapis_gpio(LAPIS_SPI_MISO,0),4*4096) ||
        !map(lapis_gpio(LAPIS_DISP_ID,0),4096) || !map(lapis_gpio(LAPIS_PANEL_RESET,0),4096) ||
        !map(lapis_gpio(LAPIS_TS_RESET,0),2*4096)) return false;
    device.bus.pins.io={nullptr,pinRead,pinWrite};
    device.spi.se={se,readReg,writeReg,delay};
    device.spi.wrapper={wrapper,readReg,nullptr,nullptr};
    device.spi.poll_limit=200000;
    auto &in=device.input;
    in.spi=&device.spi;
    in.se={LAPIS_SPI_BASE,LAPIS_WRAPPER_BASE,0,19200000,0,0,&device.bus.pins,lapis_set_reset};
    in.bytes=LAPIS_NVT_LENGTH;
    in.sink=&device.bus;
    in.gate=lapis_poll_gate;
    in.report=lapis_hid_report;
    return true;
}

static void unmap()
{
    while (device.count) {
        auto &r=device.regions[--device.count];
        r.map->release();
        r={};
    }
}
static IOReturn powerChanged(void *,void *,natural_t msg,IOService *,void *,vm_size_t)
{
    if (msg!=kIOMessageSystemWillSleep && msg!=kIOMessageSystemWillNotSleep &&
        msg!=kIOMessageSystemHasPoweredOn) return kIOReturnSuccess;
    IOLockLock(device.mutex);
    if (!device.dying) {
        device.asleep=(msg==kIOMessageSystemWillSleep);
        if (device.asleep) {
            const bool live=native_tb520fu_gop_ready() && lapis_bus_live(&device.bus);
            int r=lapis_input_notify(&device.input,live,live,1,0);
            int released=lapis_bus_release(&device.bus);
            if (r || released) IOLog("TB520FU touch suspend failed %d/%d\n",r,released);
        } else {
            device.restart=1;
            IOLockWakeup(device.mutex,&device.asleep,false);
        }
    }
    IOLockUnlock(device.mutex);
    return kIOReturnSuccess;
}
static const OSMetaClass *hidFamilyClass()
{
    const OSSymbol *name=OSSymbol::withCString("IOHIDDevice");
    auto *meta=name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    if (name) name->release();
    return meta;
}
static bool family()
{
    // A prelinked family can already be live. As in the reference probe,
    // require the actual metaclass and its ABI before registering the subclass.
    auto *meta=hidFamilyClass();
    if (!meta) {
        (void)OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily");
        meta=hidFamilyClass();
    }
    if (!meta || meta->getClassSize()!=lapis_hid_source_size()) return false;
    void *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) return false;
    lapis_hid_register();
    return OSMetaClass::postModLoad(handle)==kOSReturnSuccess;
}
static int service()
{
    auto &bus=device.bus;
    auto &in=device.input;
    if (device.asleep) return 0;
    bool panel=native_tb520fu_gop_ready() && lapis_panel_live(&bus.pins.io);
    if (!panel || (bus.ready && !lapis_bus_live(&bus))) {
        const int r=lapis_input_notify(&in,panel,0,0,0);
        const int released=lapis_bus_release(&bus);
        device.restart=1;
        return r ? r : released;
    }
    if (!bus.ready) {
        const int r=lapis_bus_acquire(&bus,delay);
        if (r==TB710FU_NVT_ERR_TIMEOUT || r==TB710FU_NVT_ERR_STATE) {
            if (bus.changed || bus.added || bus.latch_owned) return TB710FU_NVT_ERR_BUS;
            device.restart=1;
            return 0;
        }
        if (r) return r;
    }
    if (device.restart || !in.running) {
        device.restart=0;
        return lapis_input_notify(&in,1,1,0,0);
    }
    return bus.polling ? lapis_input_event(&in) : TB710FU_NVT_ERR_STATE;
}
static void run()
{
    for (unsigned i=0;i<100 && (!native_tb520fu_gop_ready() || !IOService::getResourceService());++i)
        IOSleep(50);
    if (!native_tb520fu_gop_ready() || !IOService::getResourceService() ||
        !device.input.firmware || !family()) {
        IOLog("TB520FU input dependencies unavailable\n");
        return;
    }
    device.mutex=IOLockAlloc();
    if (!device.mutex || !setup() || !lapis_hid_publish()) {
        IOLog("TB520FU input setup failed\n");
        unmap();
        if (device.mutex) IOLockFree(device.mutex);
        return;
    }
    device.power=lapis_hid_power(powerChanged);
    if (!device.power) {
        IOLog("TB520FU input power registration failed\n");
    } else {
        unsigned waits=0;
        for (;;) {
            IOLockLock(device.mutex);
            while (device.asleep) {
                waits=0;
                IOLockSleep(device.mutex,&device.asleep,THREAD_UNINT);
            }
            int r=service();
            bool retry=device.restart;
            auto &events=device.input.touch.events;
            bool active=events.down || events.pen_in_range;
            IOLockUnlock(device.mutex);
            if (r) { IOLog("TB520FU SPI input stopped %d\n",r); break; }
            if (retry) {
                if (++waits>=200) { IOLog("TB520FU touch clocks, pins or panel unavailable\n"); break; }
                IOSleep(50);
                continue;
            }
            waits=0;
            // Do not enable the shared TLMM summary IRQ until its PDC route is
            // known. Poll the FIFO at a bounded rate, even after a lost edge.
            IOSleep(active ? 4 : 8);
        }
    }
    IOLockLock(device.mutex);
    device.dying=1;
    int stopped=lapis_input_stop(&device.input);
    if (device.input.pending_release) IOLog("TB520FU touch retiring with pending HID release\n");
    int released=lapis_bus_release(&device.bus);
    IOLockUnlock(device.mutex);
    if (stopped || released) IOLog("TB520FU bus release failed %d/%d\n",stopped,released);
    if (device.power) device.power->remove();
    lapis_hid_stop();
    unmap();
    // A power notification already waiting for the mutex must still observe
    // dying. Keep this one-shot lock alive after a successful registration.
    if (!device.power) IOLockFree(device.mutex);
}
static void worker(void *context,wait_result_t)
{
    auto *fw=static_cast<uint8_t *>(context);
    device.input.firmware=fw;
    run();
    // Any registered power callback observes dying under the mutex.
    device.input.firmware=nullptr;
    IOFreeData(fw,LAPIS_NVT_LENGTH);
    (void)thread_terminate(current_thread());
    thread_block(THREAD_CONTINUE_NULL);
}
}

extern "C" void native_tb520fu_input_start(void)
{
    int enabled=0;
    if (!PE_parse_boot_argn("tb520fu-touch",&enabled,sizeof(enabled)) || enabled!=1) return;
    if (__atomic_exchange_n(&device.requested,1u,__ATOMIC_ACQ_REL)) return;
    // Consume the loader handoff synchronously, before boot attachments retire.
    uint8_t *fw=readFirmware();
    if (!fw) {
        IOLog("TB520FU disabled touch: Tianma firmware missing or invalid\n");
        return;
    }
    thread_t thread=THREAD_NULL;
    if (kernel_thread_start(worker,fw,&thread)==KERN_SUCCESS) thread_deallocate(thread);
    else {
        IOFreeData(fw,LAPIS_NVT_LENGTH);
        IOLog("TB520FU input worker creation failed\n");
    }
}
