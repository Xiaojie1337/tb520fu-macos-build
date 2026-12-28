// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// TB520FU Lapis, 2944 x 1840 landscape. All offsets are after address and dummy.
#include "LapisTouch.h"
#include <string.h>

static int valid(const uint8_t *p, unsigned n)
{
    unsigned sum = 0;
    while (n--) sum += *p++;
    return !(sum & 255u);
}
static unsigned be16(const uint8_t *p) { return (unsigned)p[0] * 256u + p[1]; }
static int8_t tilt(int val) { return (int8_t)(val < -60 ? -60 : val > 60 ? 60 : val); }

static int fingers(struct lapis_events *s, const uint8_t *frame, struct lapis_reports *out)
{
    struct lapis_position next[10] = {{0}};
    struct tb710fu_hid_contact contacts[10];
    unsigned mask = 0, count = 0;
    for (unsigned i = 0; frame && i < 10; ++i) {
        const uint8_t *q = frame + 6*i;
        unsigned id = q[0] >> 3, code = q[0] & 7;
        if (id < 1 || id > 10 || (code != 1 && code != 2)) continue;
        unsigned x, y, w;
        if (s->protocol == 0xf1) {
            x = be16(q+1); y = be16(q+3); w = q[5];
            if (x > 18400 || y > 29440) return LAPIS_TOUCH_BAD;
            if (x == 18400) x = 18399;
            if (y == 29440) y = 29439;
            x /= 10;
            y /= 10;
        } else {
            // Legacy packets have only 12 bits per axis. Accept the native
            // portrait pixel geometry only when FWINFO declares it explicitly.
            // Never apply the F1 ten-units-per-pixel divisor to this packet.
            if (s->abs_x_max != 1840 || s->abs_y_max != 2944) return LAPIS_TOUCH_BAD;
            x = (q[1] << 4) | (q[3] >> 4);
            y = (q[2] << 4) | (q[3] & 15); w = q[4];
            if (x > s->abs_x_max || y > s->abs_y_max) return LAPIS_TOUCH_BAD;
            if (x == 1840) x = 1839;
            if (y == 2944) y = 2943;
        }
        if (mask & (1u << (id-1))) return LAPIS_TOUCH_BAD;
        next[id-1] = (struct lapis_position){(uint16_t)y, (uint16_t)(1839-x), (uint8_t)(w ? w : 1)};
        mask |= 1u << (id-1);
    }
    // A missing contact gets one explicit release using its last coordinates.
    for (unsigned i = 0; i < 10; ++i) {
        unsigned bit = 1u << i;
        if (!((mask | s->down) & bit)) continue;
        const struct lapis_position *pt = mask & bit ? &next[i] : &s->slots[i];
        contacts[count++] = (struct tb710fu_hid_contact){
            (uint8_t)(i+1), !!(mask & bit),
            (uint16_t)((pt->x*32767u+1471u)/2943u),
            (uint16_t)((pt->y*32767u+919u)/1839u)
        };
    }
    if (tb710fu_hid_touch_report(contacts, count, out->touch, sizeof(out->touch)) != sizeof(out->touch))
        return LAPIS_TOUCH_BAD;
    memcpy(s->slots, next, sizeof(next));
    s->down = (uint16_t)mask;
    return LAPIS_TOUCH;
}

static int pen(struct lapis_events *s, const uint8_t *p, struct lapis_reports *out)
{
    unsigned x = 0, y = 0, pressure = 0, in = 0, buttons = 0;
    int tx = 0, ty = 0;
    if (p) {
        if (!valid(p,14)) return LAPIS_PEN_BAD;
        if (*p == 1) {
            unsigned px = be16(p+1), py = be16(p+3);
            if (px >= 18400 || py >= 29440) return LAPIS_PEN_BAD;
            x = py; y = 18399-px; pressure = be16(p+5);
            tx = tilt((int8_t)p[8]); ty = -tilt((int8_t)p[7]);
            in = pressure || be16(p+9); buttons = (in ? p[11] & 3u : 0);
        } else if (*p != 0xff && *p != 0xf1 && *p != 0xf0) return LAPIS_PEN_BAD;
    }
    if (tb710fu_hid_pen_report(in, !!pressure, buttons & 1, !!(buttons & 2),
                                (uint16_t)x, (uint16_t)y, (uint16_t)pressure, (int8_t)tx, (int8_t)ty,
                                out->pen, sizeof(out->pen)) != sizeof(out->pen)) return LAPIS_PEN_BAD;
    s->pen_in_range = (uint8_t)in;
    return LAPIS_PEN;
}

int lapis_touch_release(struct lapis_events *s, struct lapis_reports *out)
{
    if (!s || !out) return TB710FU_NVT_ERR_PARAM;
    memset(out,0,sizeof(*out));
    out->flags = fingers(s, NULL, out);
    out->flags |= pen(s, NULL, out);
    s->watchdog = s->stylus = 0;
    return 0;
}

int lapis_decode(struct lapis_events *s, const uint8_t *p, size_t len, struct lapis_reports *out)
{
    if (!s || !p || !out || len != LAPIS_TS_BYTES) return TB710FU_NVT_ERR_PARAM;
    memset(out, 0, sizeof(*out));
    unsigned boot = 0, watchdog = 0;
    for (unsigned i = 0; i < 6; ++i) {
        boot += (p[i] == 0x77);
        watchdog += (p[i] == 0xfd || p[i] == 0xfe);
    }
    if (watchdog == 6) {
        if (++s->watchdog > 10) {
            lapis_touch_release(s,out);
            out->flags |= LAPIS_RELOAD;
        }
        out->flags |= LAPIS_WATCHDOG;
        return 0;
    }
    s->watchdog = 0;
    if (boot == 6) { out->flags = LAPIS_BOOT; return 0; }
    if (valid(p,65)) {
        if ((p[0] >> 3) == 30 && p[1] == 5) {
            if (p[2] <= 2) s->stylus = p[2];
            out->flags = LAPIS_STATUS;
            if (p[2] == 0 && s->pen_in_range) out->flags |= pen(s, NULL, out);
            return 0;
        }
        out->flags = fingers(s,p,out);
    } else out->flags = LAPIS_TOUCH_BAD;
    out->flags |= pen(s,p+65,out);
    return 0;
}

static int xfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t size)
{
    return geni_spi_transfer((struct geni_spi *)ctx,tx,rx,size,0);
}
static void delay(void *ctx, unsigned ms)
{
    struct geni_spi *spi = ctx;
    spi->se.delay_us(spi->se.ctx,ms * 1000);
}

int lapis_touch_start(struct lapis_touch *t, struct geni_spi *spi, const struct lapis_se *se,
                      const uint8_t *image, size_t size, struct tb710fu_nvt_dl_diag *diag)
{
    if (!t || !se || !spi || !se->clock_running || !se->parent_hz || se->clock_selector > 7 ||
        !se->panel_ready || se->base != LAPIS_SPI_BASE || se->wrapper != LAPIS_WRAPPER_BASE ||
        !spi->se.rd || !spi->se.wr || !spi->se.delay_us || !spi->wrapper.rd || !se->drive_gpio ||
        spi->use_dma || spi->allow_fifo_disabled || !image || size != LAPIS_FIRMWARE_BYTES)
        return TB710FU_NVT_ERR_PARAM;
    memset(t,0,sizeof(*t));
    t->bus = (struct tb710fu_nvt_bus){xfer,delay,spi};
    t->spi = spi;
    spi->poll_only = 1;
    int r = geni_spi_read_info(spi);
    if (r) return r;
    if (spi->info.geni_status & 1u) return TB710FU_NVT_ERR_STATE;
    if ((r=geni_spi_init(spi)) || (r=geni_spi_setup(spi,0,LAPIS_CS)) ||
        (r=geni_spi_set_clock(spi,LAPIS_SPI_HZ,se->parent_hz,se->clock_selector))) return r;
    if (se->drive_gpio(se->gpio_ctx,LAPIS_TS_RESET,0)) {
        (void)se->drive_gpio(se->gpio_ctx,LAPIS_TS_RESET,1);
        return TB710FU_NVT_ERR_BUS;
    }
    delay(spi,3);
    if (se->drive_gpio(se->gpio_ctx,LAPIS_TS_RESET,1)) {
        (void)se->drive_gpio(se->gpio_ctx,LAPIS_TS_RESET,1);
        return TB710FU_NVT_ERR_BUS;
    }
    delay(spi,20);
    uint8_t first[LAPIS_TS_BYTES];
    if ((r=tb710fu_nvt_chip_init(&t->chip,&t->bus,t->tx,sizeof(t->tx),t->rx,sizeof(t->rx))) ||
        (r=tb710fu_nvt_identify(&t->chip,1)) ||
        (r=tb710fu_nvt_download_firmware(&t->chip,image,size,diag)) ||
        (r=tb710fu_nvt_read(&t->chip,TB710FU_NVT_EVENT_BUF,first,sizeof(first))) ||
        (r=tb710fu_nvt_read_fw_info(&t->chip,TB710FU_NVT_EVENT_BUF,&t->fw))) return r;
    t->events.protocol = t->fw.proto;
    t->events.abs_x_max = t->fw.abs_x_max;
    t->events.abs_y_max = t->fw.abs_y_max;
    t->active = 1;
    return 0;
}

// Called only after the event source is armed.
int lapis_touch_enable_pen(struct lapis_touch *t)
{
    if (!t || !t->active) return TB710FU_NVT_ERR_STATE;
    int r = tb710fu_nvt_set_pen_support(&t->chip,1);
    t->pen_enabled = !r;
    return r;
}

int lapis_touch_read(struct lapis_touch *t, struct lapis_reports *out)
{
    if (!t || !out || !t->active) return TB710FU_NVT_ERR_STATE;
    uint8_t payload[LAPIS_TS_BYTES];
    int r = tb710fu_nvt_read(&t->chip,TB710FU_NVT_EVENT_BUF,payload,sizeof(payload));
    if (r) { t->events.watchdog = 0; return r; }
    r = lapis_decode(&t->events,payload,sizeof(payload),out);
    if (!r && (out->flags & LAPIS_RELOAD)) t->active = t->pen_enabled = 0;
    return r;
}

// Only successfully submitted contacts may be used to generate a release.
// The decoder's protocol, watchdog and FWINFO remain local to the controller.
static void contacts(struct lapis_events *dst, const struct lapis_events *src, unsigned mask)
{
    if (mask & LAPIS_TOUCH) {
        dst->down = src->down;
        memcpy(dst->slots, src->slots, sizeof(dst->slots));
    }
    if (mask & LAPIS_PEN) dst->pen_in_range = src->pen_in_range;
}

static unsigned active_reports(const struct lapis_events *e)
{
    return (e->down ? LAPIS_TOUCH : 0u) | (e->pen_in_range ? LAPIS_PEN : 0u);
}

static void submit(struct lapis_input *s, unsigned channel, const struct lapis_reports *out,
                   const struct lapis_events *next)
{
    unsigned index = channel == LAPIS_PEN;
    const uint8_t *p = index ? out->pen : out->touch;
    unsigned n = index ? sizeof(out->pen) : sizeof(out->touch);
    for (unsigned i = 0; i < 3; ++i) {
        if (i) delay(s->spi,1);
        if (!s->report(s->sink,p,n)) {
            ++s->deliveries;
            contacts(&s->reported,next,channel);
            s->pending_release &= ~channel;
            s->cooldown[index] = 0;
            return;
        }
        ++s->report_failures;
    }
    // The transport stays live. On a sustained HID failure, discard stale
    // motion and resynchronize just this service with a neutral report.
    s->pending_release |= active_reports(&s->reported) & channel;
    s->cooldown[index] = 16;
}

static void flush_releases(struct lapis_input *s, unsigned stop)
{
    if (stop) {
        s->cooldown[0] = s->cooldown[1] = 0;
        s->pending_release |= active_reports(&s->reported);
    } else {
        for (unsigned i=0;i<2;++i)
            if (s->cooldown[i]) --s->cooldown[i];
    }
    if (s->pending_release) {
        struct lapis_reports out;
        struct lapis_events neutral = s->reported;
        lapis_touch_release(&neutral,&out);
        if ((s->pending_release & LAPIS_TOUCH) && !s->cooldown[0])
            submit(s,LAPIS_TOUCH,&out,&neutral);
        if ((s->pending_release & LAPIS_PEN) && !s->cooldown[1])
            submit(s,LAPIS_PEN,&out,&neutral);
    }
    contacts(&s->touch.events,&s->reported,LAPIS_TOUCH | LAPIS_PEN);
}

// The two checksums, successful state and retry budgets are independent.
static void deliver(struct lapis_input *s, const struct lapis_reports *out)
{
    struct lapis_events *next = &s->touch.events;
    s->last_flags = out->flags;
    unsigned send = out->flags & (active_reports(next) | active_reports(&s->reported));
    if ((send & LAPIS_TOUCH) && !s->cooldown[0]) submit(s,LAPIS_TOUCH,out,next);
    if ((send & LAPIS_PEN) && !s->cooldown[1]) submit(s,LAPIS_PEN,out,next);
    contacts(next,&s->reported,LAPIS_TOUCH | LAPIS_PEN);
}

int lapis_input_stop(struct lapis_input *s)
{
    if (!s || !s->gate || !s->report) return TB710FU_NVT_ERR_PARAM;
    int rc = 0;
    const int sleep_chip = s->running && s->touch.active && s->suspended && s->panel && s->bus;
    s->running = 0;
    if (s->armed) {
        rc = s->gate(s->sink,LAPIS_TS_INTID,LAPIS_TS_IRQ,0);
        if (!rc) s->armed = 0;
    }
    // Do not issue a final transfer after the panel or QUP clock has gone away.
    if (!rc && sleep_chip) {
        const uint8_t sleep=0x11;
        rc=tb710fu_nvt_write(&s->touch.chip,TB710FU_NVT_EVENT_BUF+TB710FU_NVT_EVENT_HOST_CMD,
                              &sleep,sizeof(sleep));
    }
    flush_releases(s,1);
    s->touch.active = s->touch.pen_enabled = 0;
    return rc;
}

static int fail_input(struct lapis_input *s, int fault)
{
    int stopped = lapis_input_stop(s);
    s->failures++;
    s->fault = stopped ? stopped : fault;
    return s->fault;
}

int lapis_input_notify(struct lapis_input *s, unsigned panel, unsigned bus, unsigned suspended, unsigned hz)
{
    if (!s || !s->gate || !s->report || !s->firmware || s->bytes != LAPIS_FIRMWARE_BYTES ||
        !s->spi || panel > 1 || bus > 1 || suspended > 1) return TB710FU_NVT_ERR_PARAM;
    unsigned old_rate = s->rate;
    s->panel = s->se.panel_ready = panel;
    s->bus = s->se.clock_running = bus;
    s->suspended = suspended;
    s->rate = hz;
    if (!panel || !bus || suspended) return lapis_input_stop(s);
    // Zero indicates a still-active GOP panel without an observed refresh rate.
    if (hz && hz != 30 && hz != 60 && hz != 90 && hz != 120 && hz != 144)
        return fail_input(s,TB710FU_NVT_ERR_PARAM);
    if (s->running && old_rate == hz) return 0;
    int r = lapis_input_stop(s);
    if (r) { s->fault = r; return r; }
    struct tb710fu_nvt_dl_diag diag = {0};
    r = lapis_touch_start(&s->touch,s->spi,&s->se,s->firmware,s->bytes,&diag);
    if (r) return fail_input(s,r);
    if (diag.partitions != 16 || diag.event_buf != TB710FU_NVT_EVENT_BUF || !s->touch.fw.valid)
        return fail_input(s,TB710FU_NVT_ERR_FW);
    // Arm before draining a possible already-low edge. A racing IRQ is serialized
    // by the caller and can be handled after this read completes.
    s->armed = 1;
    r = s->gate(s->sink,LAPIS_TS_INTID,LAPIS_TS_IRQ,1);
    if (r) return fail_input(s,r);
    struct lapis_reports out;
    flush_releases(s,0);
    if ((r=lapis_touch_read(&s->touch,&out))) return fail_input(s,r);
    deliver(s,&out);
    if (lapis_touch_enable_pen(&s->touch)) s->pen_failures++;
    s->running = 1;
    s->fault = 0;
    return 0;
}

int lapis_input_event(struct lapis_input *s)
{
    if (!s || !s->running || !s->armed || !s->bus || !s->panel || s->suspended)
        return TB710FU_NVT_ERR_STATE;
    struct lapis_reports out;
    flush_releases(s,0);
    int r = lapis_touch_read(&s->touch,&out);
    if (r) return fail_input(s,r);
    deliver(s,&out);
    if (out.flags & LAPIS_RELOAD) {
        r = lapis_input_stop(s);
        if (r) { s->fault = r; return r; }
        // One attempt per watchdog episode, never recurse through the IRQ path.
        s->reloads++;
        return lapis_input_notify(s,s->panel,s->bus,s->suspended,s->rate);
    }
    return 0;
}
