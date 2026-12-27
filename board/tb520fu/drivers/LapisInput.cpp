// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Input is auxiliary until IOHIDFamily ABI and the private local firmware object
// have been verified for this collection. All SPI and HID work is serialized.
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
#include "LapisPins.h"

extern kmod_info_t g_kernel_kmod_info;
extern "C" {
extern const uint32_t native_touch_firmware_size;
extern const uint8_t native_touch_firmware[];
IOReturn armcpu_spi_share(uint32_t,void (*)(void *),void *);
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
    unsigned count,requested,signal,asleep,restart,dying;
    IOLock *mutex;
    IONotifier *power;
    struct geni_spi spi;
    struct lapis_pin_state pins;
    struct lapis_input input;
};
static Transport device;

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
    if (pa!=lapis_gpio(LAPIS_TS_RESET,LAPIS_GPIO_IO) &&
        pa!=lapis_gpio(LAPIS_TS_IRQ,LAPIS_IRQ_CFG) && pa!=lapis_gpio(LAPIS_TS_IRQ,LAPIS_IRQ_STATUS))
        panic("TB520FU invalid touch GPIO role");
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
    device.pins.io={nullptr,pinRead,pinWrite};
    device.spi.se={se,readReg,writeReg,delay};
    device.spi.wrapper={wrapper,readReg,nullptr,nullptr};
    device.spi.poll_limit=200000;
    auto &in=device.input;
    in.spi=&device.spi;
    in.se={LAPIS_SPI_BASE,LAPIS_WRAPPER_BASE,0,19200000,0,0,&device.pins,lapis_set_reset};
    in.firmware=native_touch_firmware;
    in.bytes=native_touch_firmware_size;
    in.sink=&device.pins;
    in.gate=[](void *ctx,unsigned id,unsigned pin,unsigned enable) -> int {
        return lapis_irq_gate(static_cast<lapis_pin_state *>(ctx),id,pin,enable);
    };
    in.report=lapis_hid_report;
    return true;
}

static void wake()
{
    if (!__atomic_exchange_n(&device.signal,1u,__ATOMIC_ACQ_REL))
        thread_wakeup(reinterpret_cast<event_t>(&device.signal));
}
static void gpioIrq(void *ctx)
{
    // The upstream ArmCpu shared route has no detach. Keep the state and the
    // mapping live permanently and never mask a summary interrupt for other pins.
    if (lapis_ack_touch(static_cast<lapis_pin_state *>(ctx))) wake();
}
static IOReturn powerChanged(void *,void *,natural_t msg,IOService *,void *,vm_size_t)
{
    if (msg!=kIOMessageSystemWillSleep && msg!=kIOMessageSystemWillNotSleep &&
        msg!=kIOMessageSystemHasPoweredOn) return kIOReturnSuccess;
    IOLockLock(device.mutex);
    if (!device.dying) {
        device.asleep=(msg==kIOMessageSystemWillSleep);
        if (device.asleep) {
            int r=lapis_input_notify(&device.input,0,0,1,0);
            if (r) IOLog("TB520FU touch suspend failed %d\n",r);
        } else {
            device.restart=1;
            wake();
        }
    }
    IOLockUnlock(device.mutex);
    return kIOReturnSuccess;
}
static bool family()
{
    if (OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily")!=kOSReturnSuccess) return false;
    const OSSymbol *name=OSSymbol::withCString("IOHIDDevice");
    auto *meta=name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    if (name) name->release();
    if (!meta || meta->getClassSize()!=lapis_hid_source_size()) return false;
    void *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) return false;
    lapis_hid_register();
    return OSMetaClass::postModLoad(handle)==kOSReturnSuccess;
}
static int service()
{
    auto &io=device.pins.io;
    auto &in=device.input;
    if (device.asleep) return 0;
    bool panel=native_tb520fu_gop_ready() && lapis_panel_live(&io);
    bool bus=panel && lapis_pinmux_ready(&io) && lapis_qup_live(&io);
    if (!bus) {
        const int r=lapis_input_notify(&in,panel,bus,0,0);
        device.restart=1;
        return r;
    }
    if (device.restart || !in.running) {
        device.restart=0;
        return lapis_input_notify(&in,1,1,0,0);
    }
    return lapis_input_event(&in);
}
static void run()
{
    for (unsigned i=0;i<100 && (!native_tb520fu_gop_ready() || !IOService::getResourceService());++i)
        IOSleep(50);
    if (!native_tb520fu_gop_ready() || !IOService::getResourceService() ||
        native_touch_firmware_size!=LAPIS_FIRMWARE_BYTES || !family()) {
        IOLog("TB520FU input dependencies unavailable\n");
        return;
    }
    device.mutex=IOLockAlloc();
    if (!device.mutex || !setup() || !lapis_hid_publish()) {
        IOLog("TB520FU input setup failed\n");
        return;
    }
    device.power=lapis_hid_power(powerChanged);
    if (!device.power || armcpu_spi_share(LAPIS_TS_INTID,gpioIrq,&device.pins)!=kIOReturnSuccess) {
        IOLog("TB520FU input power or TLMM registration failed\n");
    } else {
        unsigned waits=0;
        for (;;) {
            IOLockLock(device.mutex);
            int r=service();
            bool retry=device.restart && !device.asleep;
            IOLockUnlock(device.mutex);
            if (r) { IOLog("TB520FU SPI input stopped %d\n",r); break; }
            if (retry) {
                if (++waits>=100) { IOLog("TB520FU touch clocks, pins or panel unavailable\n"); break; }
                IOSleep(50);
                continue;
            }
            waits=0;
            event_t event=reinterpret_cast<event_t>(&device.signal);
            // Publish the wait before checking for an IRQ that raced start or service.
            if (assert_wait(event,THREAD_UNINT)==THREAD_WAITING) {
                if (__atomic_load_n(&device.signal,__ATOMIC_ACQUIRE)) thread_wakeup(event);
                thread_block(THREAD_CONTINUE_NULL);
            }
            __atomic_store_n(&device.signal,0u,__ATOMIC_RELEASE);
        }
    }
    IOLockLock(device.mutex);
    device.dying=1;
    int stopped=lapis_input_stop(&device.input);
    IOLockUnlock(device.mutex);
    if (stopped) IOLog("TB520FU GPIO162 release failed %d\n",stopped);
    if (device.power) device.power->remove();
    lapis_hid_stop();
}
static void worker(void *,wait_result_t)
{
    run();
    (void)thread_terminate(current_thread());
    thread_block(THREAD_CONTINUE_NULL);
}
}

extern "C" void native_tb520fu_input_start(void)
{
    int enabled=0;
    if (!PE_parse_boot_argn("tb520fu-touch",&enabled,sizeof(enabled)) || enabled!=1) return;
    if (__atomic_exchange_n(&device.requested,1u,__ATOMIC_ACQ_REL)) return;
    thread_t thread=THREAD_NULL;
    if (kernel_thread_start(worker,nullptr,&thread)==KERN_SUCCESS) thread_deallocate(thread);
    else IOLog("TB520FU input worker creation failed\n");
}
