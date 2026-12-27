/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * TB520FU only. Conventional Armv8.3 system registers are shared across
 * exception levels. Each transition installs all five destination keys.
 * SM8650 TRNG register layout: linux-lapis 48173af51b28bd9b8b399d4ee8f90d06c0d333ca.
 */
#ifndef LAPIS_PLATFORM_PAUTH_ASM_H
#define LAPIS_PLATFORM_PAUTH_ASM_H

/* The input to the application key derivation is separate from the kernel
 * register image. Hardware is sampled at cold start with the MMU off. */
#define LAPIS_PAC_IMAGE_BYTES 80
#define LAPIS_PAC_MASTER_BYTES 32
#define LAPIS_PAC_READY_OFFSET 112
#define LAPIS_BOOT_SEED_BYTES 256

.macro LAPIS_PAC_ADDRESS dest, sym
    adrp    \dest, \sym@page
    add     \dest, \dest, \sym@pageoff
.endmacro

/* Keep this usable at EL0 exception entry when only x0/x1 have been saved. */
.macro LAPIS_INSTALL_A addr, tmp
    ldr \tmp, [\addr, #0]
    msr APIAKeyLo_EL1, \tmp
    ldr \tmp, [\addr, #8]
    msr APIAKeyHi_EL1, \tmp
    ldr \tmp, [\addr, #16]
    msr APDAKeyLo_EL1, \tmp
    ldr \tmp, [\addr, #24]
    msr APDAKeyHi_EL1, \tmp
.endmacro

.macro LAPIS_INSTALL_ALL addr, tmp
    LAPIS_INSTALL_A \addr, \tmp
    ldr \tmp, [\addr, #32]
    msr APIBKeyLo_EL1, \tmp
    ldr \tmp, [\addr, #40]
    msr APIBKeyHi_EL1, \tmp
    ldr \tmp, [\addr, #48]
    msr APDBKeyLo_EL1, \tmp
    ldr \tmp, [\addr, #56]
    msr APDBKeyHi_EL1, \tmp
    ldr \tmp, [\addr, #64]
    msr APGAKeyLo_EL1, \tmp
    ldr \tmp, [\addr, #72]
    msr APGAKeyHi_EL1, \tmp
    mov \tmp, xzr
    isb
.endmacro

/* No configuration writes and no timer-based fallback. At 19.2 MHz the
 * hardware has 10 ms per word. A stuck interface also has an iteration cap.
 * The first two words are compared as 64 bits with the preceding sample.
 * x0=destination, x1=length in bytes (a positive multiple of eight). */
.macro LAPIS_FILL_TRNG failure
    movz x2, #0x3000
    movk x2, #0x010c, lsl #16
    mov x3, xzr
    mov x4, xzr
Llapis_sample_\@:
    mrs x5, CNTPCT_EL0
    movz x6, #0xee00
    movk x6, #2, lsl #16
    add x5, x5, x6
    mov x6, #0x100000
Llapis_poll_\@:
    ldr w7, [x2, #4]
    tbnz w7, #0, Llapis_ready_\@
    mrs x7, CNTPCT_EL0
    cmp x7, x5
    b.hs \failure
    subs x6, x6, #1
    b.ne Llapis_poll_\@
    b \failure
Llapis_ready_\@:
    dmb sy
    ldr w7, [x2]
    dmb sy
    str w7, [x0, x3]
    add x3, x3, #4
    tbnz x3, #2, Llapis_sample_\@
    add x7, x0, x3
    ldur x7, [x7, #-8]
    cmp x7, x4
    b.eq \failure
    cmn x7, #1
    b.eq \failure
    mov x4, x7
    cmp x3, x1
    b.lo Llapis_sample_\@
    mov x4,xzr
    mov x7,xzr
.endmacro

/* x21 is zero exclusively on the primary cold path. All warm paths must
 * reuse the already initialized EL1 keys, including on another core. */
.macro LAPIS_PAC_START reset=x21
    LAPIS_PAC_ADDRESS x0, EXT(lapis_el1_pac)
    cbnz \reset, Llapis_reuse_\@
    mov x1, #LAPIS_PAC_READY_OFFSET
    LAPIS_FILL_TRNG Llapis_halt_\@
    LAPIS_PAC_ADDRESS x0, EXT(lapis_boot_entropy)
    mov x1, #LAPIS_BOOT_SEED_BYTES
    LAPIS_FILL_TRNG Llapis_halt_\@
    LAPIS_PAC_ADDRESS x0, EXT(lapis_el1_pac)
    dsb sy
    mov x1, #1
    str x1, [x0, #LAPIS_PAC_READY_OFFSET]
    dsb sy
Llapis_reuse_\@:
    ldr x1, [x0, #LAPIS_PAC_READY_OFFSET]
    cmp x1, #1
    b.ne Llapis_halt_\@
    dmb sy
    LAPIS_INSTALL_ALL x0,x1
    mov x0, xzr
    b Llapis_started_\@
Llapis_halt_\@:
    mov x4,xzr
    mov x7,xzr
    wfe
    b Llapis_halt_\@
Llapis_started_\@:
.endmacro

.macro LAPIS_PAC_ENTRY
    LAPIS_PAC_ADDRESS x0, EXT(lapis_el1_pac)
    LAPIS_INSTALL_ALL x0,x1
.endmacro

/* Called only after the kernel has authenticated the return state and
 * before it restores x2-x5. This code never changes the SCTLR enables. */
.macro LAPIS_PAC_EXIT mode=w2
    mrs x2,SPSR_EL1
    tst \mode, #PSR64_MODE_EL_MASK
    b.ne Llapis_kernel_return_\@
    mrs x2,TPIDR_EL1
    add x3,x2,TH_LAPIS_PAC
    ldr x2,[x3]
    cbz x2,Llapis_no_state_\@
    AUTDA_DIVERSIFIED x2, address=x3, diversifier=TH_LAPIS_PAC_DIVERSIFIER
    LAPIS_INSTALL_ALL x2,x3
    b Llapis_kernel_return_\@
Llapis_no_state_\@:
    brk #BRK_AUTDA_FAILURE
    b Llapis_no_state_\@
Llapis_kernel_return_\@:
.endmacro
#endif
