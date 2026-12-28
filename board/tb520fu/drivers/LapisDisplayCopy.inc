// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Upstream-Ref: UniXNU/GopFramebuffer@b0d812d578efa2acb005b66f73168891719af09a
// NativeLegacyDisplay methods. The work loop serializes validation and copy.
    struct Plane {
        IOMemoryDescriptor *memory;
        uint64_t stride,base,span;
        bool half;
    };
    static bool readPlane(OSObject *surface,uint32_t width,uint32_t height,Plane &p)
    {
        if (!surface || !surface->metaCast("IOSurface") ||
            native_legacy_surface_width(surface)<width || native_legacy_surface_height(surface)<height)
            return false;
        const uint32_t format=native_legacy_surface_format(surface);
        const uint32_t planes=native_legacy_surface_planes(surface);
        if (planes>1 || !nativeScanoutFormat(format,planes)) return false;
        p.memory=native_legacy_surface_descriptor(surface);
        if (!p.memory || !p.memory->metaCast("IOMemoryDescriptor")) return false;
        p.half=nativeHalf(format,planes);
        p.stride=native_legacy_surface_stride(surface);
        p.base=native_legacy_surface_base_offset(surface);
        return lapisPlane(width,height,format,planes,p.base,p.stride,p.memory->getLength(),&p.span);
    }

    // Called only on the owning work loop. Keep the console until the first
    // complete store. The first successful retirement must never clear it.
    IOReturn copyToFirmware(OSObject *surface)
    {
        uint32_t width=0,height=0;
        getDisplayDimensions(&width,&height);
        if (!primary || !native_legacy_gop_mapping_observed(this,bootMapping,width,height))
            return kIOReturnNotReady;
        auto dst=reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress());
        const auto bytes=bootMapping->getLength();
        if (!surface) {
            if (!native_legacy_fill_pixels(dst,bytes,LAPIS_ROW_BYTES,width,height,0xff000000u))
                return kIOReturnBadArgument;
        } else {
            Plane p={};
            if (!readPlane(surface,width,height,p)) return kIOReturnBadArgument;
            // Map precisely the visible plane. Never flush a length truncated
            // to 32 bits and never start at the descriptor's plane-table origin.
            IOMemoryMap *source=p.memory->createMappingInTask(kernel_task,0,
                kIOMapAnywhere|kIOMapReadOnly|kIOMapCopybackCache,p.base,p.span);
            if (!source || !source->getVirtualAddress() || source->getLength()!=p.span ||
                source->getVirtualAddress() & (p.half?7u:3u)) {
                OSSafeReleaseNULL(source);
                return kIOReturnNoMemory;
            }
            const auto src=reinterpret_cast<const void *>(source->getVirtualAddress());
            bool ok=native_legacy_copy_layout(dst,bytes,LAPIS_ROW_BYTES,src,p.span,p.stride,width,height);
            if (ok) {
                flush_dcache64((addr64_t)source->getVirtualAddress(),(unsigned)p.span,false);
                ok=p.half ? convertHalfRows(dst,bytes,LAPIS_ROW_BYTES,src,p.span,p.stride,width,height)
                          : native_legacy_copy_pixels(dst,bytes,LAPIS_ROW_BYTES,src,p.span,p.stride,width,height);
            }
            source->release();
            if (!ok) return kIOReturnBadArgument;
        }
        __asm__ volatile("dsb sy" ::: "memory");
        if (!consoleReleased) {
            consoleReleased=true;
            PE_initialize_console(nullptr,kPEDisableScreen);
        }
        return kIOReturnSuccess;
    }

    void kickOnce()
    {
        unsigned enabled=0;
        PE_parse_boot_argn("offline-legacy-transfer",&enabled,sizeof(enabled));
        if (enabled!=1 || !logicalPM || !bootMapping || !primary || transferred) return;
        const auto request=pendingSwapRequest();
        if (!request || !isValidated(request)) return;
        OSObject *surface=nullptr;
        memcpy(&surface,reinterpret_cast<const unsigned char *>(request)+kRequestSurfaces,sizeof(surface));
        const IOReturn rc=copyToFirmware(surface);
        native_legacy_transfer_observed(rc,request,rc==kIOReturnSuccess ? LAPIS_FRAME_BYTES : 0);
        if (rc!=kIOReturnSuccess) return;
        transferred=true;
        finishTransfer(request);
    }

    IOReturn swap_submit(IOMFBSwapRec *record,IOUserClient *client,uint32_t *result) override
    {
        return native_legacy_parent_swap_submit(this,record,client,result);
    }
    IOReturn getDigitalModeBlock(task_t,uint32_t block,uint32_t offset,
        const uint64_t *,uint32_t parameterCount,uint8_t *output,size_t length) const override
    {
        if (block!=65) return kIOReturnUnsupported;
        const uint32_t mode[11]={0,kDisplayColorID,kDisplayTimingID};
        if (offset || parameterCount || !output || length!=sizeof(mode)) return kIOReturnBadArgument;
        if (!primary || !bootMapping) return kIOReturnNotReady;
        memcpy(output,mode,sizeof(mode));
        return kIOReturnSuccess;
    }
    // Use the family's OSAsyncReference64 delivery. No IOSharedQueue is advertised.
    bool finfoSupportIOSharedQueue() override { return false; }
    uint64_t lastCopyAbs=0,lastCopyContinuous=0;
