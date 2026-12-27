// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Match the locked 26C5035r IOHIDFamily layout and late class registration.
// Keep the compiler's real inheritance, constructors and arm64e dispatch.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOService.h>
#include <IOKit/IOLib.h>
#include <IOKit/hid/IOHIDDevice.h>
#include <IOKit/pwr_mgt/RootDomain.h>
#include <libkern/OSKextLib.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include "LapisBoard.h"
#include "LapisTouch.h"

class LapisDigitizer final : public IOHIDDevice {
    OSDeclareDefaultStructors(LapisDigitizer)
    bool isPen;
    const char *label() const { return isPen ? "TB520FU Stylus" : "TB520FU Touchscreen"; }
public:
    bool configure(bool pen)
    {
        isPen=pen;
        return setProperty("Product",label()) &&
               setProperty("Transport","SPI") &&
               setProperty("PrimaryUsagePage",0x0du,32) &&
               setProperty("PrimaryUsage",isPen ? 2u : 4u,32) &&
               setProperty("Built-In",kOSBooleanTrue) &&
               setProperty("DisplayIntegrated",kOSBooleanTrue) &&
               setProperty("kUSBContainerID",LAPIS_DISPLAY_CONTAINER) &&
               setProperty("displayUUID",LAPIS_DISPLAY_CONTAINER) &&
               setProperty("DigitizerCollectionDispatch",kOSBooleanTrue) &&
               setProperty("HIDDefaultBehavior",kOSBooleanTrue);
    }
    OSString *newTransportString() const override { return OSString::withCString("SPI"); }
    OSString *newProductString() const override { return OSString::withCString(label()); }
    OSNumber *newVendorIDNumber() const override { return OSNumber::withNumber(0x17efu,32); }
    OSNumber *newProductIDNumber() const override { return OSNumber::withNumber(isPen ? 7u : 1u,32); }
    IOReturn newReportDescriptor(IOMemoryDescriptor **output) const override
    {
        if (!output) return kIOReturnBadArgument;
        const uint8_t *data=isPen ? tb710fu_hid_pen_descriptor : tb710fu_hid_touch_descriptor;
        unsigned n=isPen ? tb710fu_hid_pen_descriptor_bytes : tb710fu_hid_touch_descriptor_bytes;
        *output=IOBufferMemoryDescriptor::withBytes(data,n,kIODirectionNone);
        return *output ? kIOReturnSuccess : kIOReturnNoMemory;
    }
    IOReturn submit(const uint8_t *data,unsigned n)
    {
        if (!data || n!=(isPen ? TB710FU_HID_PEN_BYTES : TB710FU_HID_TOUCH_BYTES) ||
            data[0]!=(isPen ? TB710FU_HID_PEN_REPORT_ID : TB710FU_HID_TOUCH_REPORT_ID))
            return kIOReturnBadArgument;
        IOBufferMemoryDescriptor *buffer=IOBufferMemoryDescriptor::withBytes(data,n,kIODirectionNone);
        if (!buffer) return kIOReturnNoMemory;
        IOReturn r=handleReport(buffer,kIOHIDReportTypeInput,0);
        buffer->release();
        return r;
    }
};
OSDefineMetaClassAndStructors(LapisDigitizer,IOHIDDevice)

namespace {
LapisDigitizer *touch;
LapisDigitizer *stylus;
LapisDigitizer *publish(IOService *provider,bool pen)
{
    LapisDigitizer *d=new LapisDigitizer;
    if (!d) return nullptr;
    if (!d->init() || !d->configure(pen) || !d->attach(provider)) {
        d->release();
        return nullptr;
    }
    if (!d->start(provider)) {
        d->detach(provider);
        d->release();
        return nullptr;
    }
    // IOHIDDevice::start already registers a service unless explicitly opted out.
    return d;
}
void retire(LapisDigitizer *&d)
{
    if (!d) return;
    d->terminate(kIOServiceRequired|kIOServiceSynchronous);
    d->release();
    d=nullptr;
}
}

// The same single worker owns publication, report delivery and shutdown.
extern "C" void lapis_hid_stop(void)
{
    retire(stylus);
    retire(touch);
}
extern "C" bool lapis_hid_publish(void)
{
    IOService *resources=IOService::getResourceService();
    if (!resources || touch || stylus) return false;
    touch=publish(resources,false);
    if (!touch) return false;
    stylus=publish(resources,true);
    if (!stylus) { lapis_hid_stop(); return false; }
    return true;
}
extern "C" int lapis_hid_report(void *,const uint8_t *data,unsigned n)
{
    if (!data || !n) return TB710FU_NVT_ERR_PARAM;
    LapisDigitizer *d=data[0]==TB710FU_HID_PEN_REPORT_ID ? stylus : touch;
    if (!d) return TB710FU_NVT_ERR_STATE;
    return d->submit(data,n)==kIOReturnSuccess ? 0 : TB710FU_NVT_ERR_BUS;
}
extern "C" size_t lapis_hid_source_size(void) { return sizeof(IOHIDDevice); }
extern "C" IONotifier *lapis_hid_power(IOServiceInterestHandler action)
{
    return registerSleepWakeInterest(action,nullptr,nullptr);
}
