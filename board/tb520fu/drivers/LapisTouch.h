// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// NT36532E wire details checked against linux-lapis@48173af5.
#pragma once
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
#include "Tb710fuHid.h"
#include "Tb710fuNvt.h"
#include "GeniSpi.h"

enum {
    LAPIS_SPI_BASE = 0xa90000, LAPIS_SPI_BYTES = 0x4000, LAPIS_SPI_GIC = 357,
    LAPIS_WRAPPER_BASE = 0xac0000, LAPIS_SPI_HZ = 9600000, LAPIS_CS = 0,
    LAPIS_TS_RESET = 161, LAPIS_TS_IRQ = 162, LAPIS_TLMM_SPI = 208,
    LAPIS_TS_INTID = LAPIS_TLMM_SPI + 32, LAPIS_PANEL_RESET = 133,
    LAPIS_TS_BYTES = 120, LAPIS_TS_WIRE = 122, LAPIS_FIRMWARE_BYTES = 245760,
    LAPIS_TOUCH = 1, LAPIS_PEN = 2, LAPIS_STATUS = 4, LAPIS_RELOAD = 8,
    LAPIS_TOUCH_BAD = 16, LAPIS_PEN_BAD = 32, LAPIS_BOOT = 64, LAPIS_WATCHDOG = 128
};
struct lapis_position {
    uint16_t x, y;
    uint8_t width;
};
struct lapis_events {
    struct lapis_position slots[10];
    uint16_t down;
    uint16_t abs_x_max, abs_y_max;
    uint8_t protocol, watchdog, stylus, pen_in_range;
};
struct lapis_reports {
    uint8_t touch[TB710FU_HID_TOUCH_BYTES], pen[TB710FU_HID_PEN_BYTES];
    unsigned flags;
};
struct lapis_touch {
    struct geni_spi *spi;
    struct tb710fu_nvt_bus bus;
    struct tb710fu_nvt_chip chip;
    struct tb710fu_nvt_fw_info fw;
    struct lapis_events events;
    uint8_t tx[2049], rx[LAPIS_TS_WIRE];
    unsigned active, pen_enabled;
};
struct lapis_se {
    uintptr_t base, wrapper;
    unsigned clock_running, parent_hz, clock_selector, panel_ready;
    void *gpio_ctx;
    int (*drive_gpio)(void *ctx, unsigned pin, unsigned high);
};
// One serialized worker owns all fields. Lapis polls the touch controller while
// the panel and clocks are present. No shared interrupt handles these fields.
struct lapis_input {
    struct lapis_touch touch;
    struct geni_spi *spi;
    struct lapis_se se;
    const uint8_t *firmware;
    size_t bytes;
    void *sink;
    int (*gate)(void *, unsigned intid, unsigned pin, unsigned enable);
    int (*report)(void *, const uint8_t *bytes, unsigned length);
    unsigned running, armed, panel, bus, suspended, rate, reloads;
    unsigned failures, last_flags, deliveries, pen_failures;
    // One bit per HID service. A failed release must precede its next press.
    unsigned pending_release, report_failures;
    uint8_t cooldown[2];
    struct lapis_events reported;
    int fault;
};
int lapis_input_notify(struct lapis_input *, unsigned panel, unsigned bus, unsigned suspended, unsigned panel_hz);
int lapis_input_event(struct lapis_input *);
int lapis_input_stop(struct lapis_input *);
int lapis_decode(struct lapis_events *, const uint8_t *, size_t, struct lapis_reports *);
int lapis_touch_start(struct lapis_touch *, struct geni_spi *, const struct lapis_se *,
                      const uint8_t *verified_firmware, size_t size, struct tb710fu_nvt_dl_diag *);
int lapis_touch_read(struct lapis_touch *, struct lapis_reports *);
int lapis_touch_release(struct lapis_events *, struct lapis_reports *);
int lapis_touch_enable_pen(struct lapis_touch *);
#ifdef __cplusplus
}
#endif
