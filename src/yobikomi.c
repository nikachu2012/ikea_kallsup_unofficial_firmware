/*
 * yobikomi: the app task of the KALLSUP yobikomi firmware.
 *
 * Plays one of two sound files from the internal flash (tone/no4.*, tone/no2.*) over and over.
 * No Bluetooth. Buttons (each click counts at once, see ALL_KEY_EVENT_CLICK_ONLY in the board file):
 *   Sound button (PG8):  click = volume +1, long press = the other sound
 *   System button (PB1): click = volume -1, held about 2 s = power off; from off, a press = power on
 * Connecting the battery leaves it off. Holding the Sound button while it starts (battery or System
 * button) for 2 s enters the boot ROM's USB download mode (UBOOT) for reflashing.
 * LED (LED1, three channels): on while playing, a short dark blink when the volume or the sound
 * changes, red after a low-battery warning, blue while the Sound button is held at start.
 * Low battery: a warning sound every minute (tone/low_power.*), power off at the SDK's limit.
 * Every power-on starts with no4. The volume is kept across power-offs (VM item CFG_MUSIC_VOL).
 * Charging (USB-C, the chip's charger, the SDK's settings: 4.2 V, 200 mA): also while it plays.
 * Plugged in while off, it charges and stays quiet: LED red = charging, green = full, red blinking =
 * held off by the battery temperature; hold the System button about 2 s to play. The battery
 * temperature (NTC) is watched as the stock firmware does: charging stops outside about 0 .. 45 C,
 * and at about 60 C the speaker switches off.
 *
 * Written for the JieLi AC701N soundbox SDK (public); this file only uses the SDK's public API.
 *
 * SPDX-License-Identifier: MIT
 */
#include "system/includes.h"
#include "app_config.h"
#include "app_task.h"
#include "app_main.h"
#include "tone_player.h"
#include "audio_config.h"
#include "key_event_deal.h"
#include "user_cfg.h"
#include "app_power_manage.h"
#include "audio_dec.h"
#include "asm/mcpwm.h"
#include "asm/power/power_reset.h"
#include "asm/charge.h"
#include "asm/adc_api.h"
#include "app_charge.h"

#if TCFG_APP_YOBIKOMI_EN

#define LOG_TAG_CONST       APP
#define LOG_TAG             "[YOBIKOMI]"
#define LOG_ERROR_ENABLE
#define LOG_INFO_ENABLE
#include "debug.h"

/* key messages of this task (outside the SDK's KEY_xxx range, which starts at 0x80) */
enum {
    KEY_YB_VOL_UP = 0x7F00,
    KEY_YB_VOL_DOWN,
    KEY_YB_NEXT,
    KEY_YB_PWR_LONG,
    KEY_YB_PWR_HOLD,
    KEY_YB_PWR_UP,
};

#define POWER_KEY_PORT      TCFG_IOKEY_POWER_ONE_PORT
#define OFF_HOLDS           8       /* HOLD events after LONG before power-off (about 2 s in all) */
#define RETRY_MS            1000
#define VOL_DEFAULT         12      /* first power-on; of get_max_sys_vol() = 16, i.e. -12 dB */
#define UBOOT_HOLD_MS       2000    /* Sound button held this long at start: USB download mode */
#define BLINK_MS            80

/* LED1: three channels, each lit while its pin is low, driven by timer PWM at 1 kHz.
   Pins and timers as the stock firmware sets them up (README, "LED"). */
#define LED_R_PORT          IO_PORTG_06
#define LED_G_PORT          IO_PORTG_02
#define LED_B_PORT          IO_PORTG_01
#define LED_R_TIMER         JL_TIMER5
#define LED_G_TIMER         JL_TIMER2
#define LED_B_TIMER         JL_TIMER4
#define LED_FULL            10000   /* PWM duty scale of the SDK's timer_pwm_init() */

struct yb_rgb {
    u16 r, g, b;                    /* brightness, 0 .. LED_FULL */
};
static const struct yb_rgb YB_DARK  = { 0, 0, 0 };
static const struct yb_rgb YB_WHITE = { LED_FULL, 7786, 2123 };   /* the stock firmware's everyday mix */
static const struct yb_rgb YB_RED   = { LED_FULL, 0, 0 };
static const struct yb_rgb YB_BLUE  = { 0, 0, LED_FULL };
static const struct yb_rgb YB_GREEN = { 0, LED_FULL, 0 };

/* Gain of each volume level for the tones' digital volume (16384 = 0 dB), 3 dB a step.
   Without a table the SDK scales linearly (level / max), so the upper levels differ by
   well under 1 dB and cannot be heard apart. Used by audio_dec_tone.c (patches/). */
#if SYS_MAX_VOL != 16
#error "yb_vol_list has 16 levels: get_max_sys_vol() must be 16"
#endif
const u16 yb_vol_list[16 + 1] = {
    0,                                                      /* 0: silent */
    92, 130, 184, 260, 367, 518, 732, 1034,                 /* 1..8:  -45 .. -24 dB */
    1460, 2063, 2914, 4115, 5813, 8211, 11599, 16384,       /* 9..16: -21 ..   0 dB */
};

/* [key value][event]: click, long, hold, up, double, triple, 4th, 5th, user
   key value 0 = System button (PB1), 1 = Sound button (PG8), see iokey_list in the board file.
   With ALL_KEY_EVENT_CLICK_ONLY there are no double .. fifth clicks: every click comes alone. */
const u16 yobikomi_key_io_table[KEY_IO_NUM_MAX][KEY_EVENT_MAX] = {
    [0] = {
        KEY_YB_VOL_DOWN, KEY_YB_PWR_LONG, KEY_YB_PWR_HOLD, KEY_YB_PWR_UP,
        KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL
    },
    [1] = {
        KEY_YB_VOL_UP, KEY_YB_NEXT, KEY_NULL, KEY_NULL,
        KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL
    },
    [2 ... KEY_IO_NUM_MAX - 1] = {
        KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL, KEY_NULL
    },
};

#define LIST(name) { TONE_REPEAT_BEGIN(-1), TONE_RES_ROOT_PATH "tone/" name ".*", TONE_REPEAT_END(), NULL }
static const char *yb_lists[][4] = {
    LIST("no4"),
    LIST("no2"),
};

static struct {
    u8 track;           /* index into yb_lists */
    u8 gen;             /* counts yb_play calls: callbacks of a list we replaced ourselves are dropped */
    u8 pwr;             /* System button: 0 = still held from switching on, 1 = armed, 2.. = LONG and HOLDs */
    u8 low_battery;     /* a low-battery warning came: the LED is red */
    u16 retry_timer;
    u16 blink_timer;
} yb;

static void yb_led_set(const struct yb_rgb *c)
{
    static u8 ready;
    if (!ready) {               /* all three dark to start with (duty LED_FULL = high = off) */
        timer_pwm_init(LED_R_TIMER, LED_R_PORT, 1000, LED_FULL);
        timer_pwm_init(LED_G_TIMER, LED_G_PORT, 1000, LED_FULL);
        timer_pwm_init(LED_B_TIMER, LED_B_PORT, 1000, LED_FULL);
        ready = 1;
    }
    set_timer_pwm_duty(LED_R_TIMER, LED_FULL - c->r);
    set_timer_pwm_duty(LED_G_TIMER, LED_FULL - c->g);
    set_timer_pwm_duty(LED_B_TIMER, LED_FULL - c->b);
}

static void yb_led_show(void)
{
    yb_led_set(yb.low_battery ? &YB_RED : &YB_WHITE);
}

static void yb_blink_end(void *priv)
{
    yb.blink_timer = 0;
    yb_led_show();
}

/* a short dark blink: something changed */
static void yb_blink(void)
{
    if (yb.blink_timer) {
        sys_timeout_del(yb.blink_timer);
    }
    yb_led_set(&YB_DARK);
    yb.blink_timer = sys_timeout_add(NULL, yb_blink_end, BLINK_MS);
}

static void yb_tone_end(void *priv, int flag);

static u32 yb_id(void)
{
    return ((u32)yb.track << 8) | yb.gen;
}

static void yb_play(void)
{
    yb.gen++;
    int err = tone_play_with_callback_by_list((const char **)yb_lists[yb.track], 1, yb_tone_end, (void *)yb_id());
    if (err) {
        log_error("play %d failed: %d", yb.track, err);
    }
}

static bool yb_active(void)
{
    return app_get_curr_task() == APP_YOBIKOMI_TASK && !app_next_task && !app_var.goto_poweroff_flag;
}

/* the list stopped (another tone cut it, or it ran out): start it again once nothing else plays */
static void yb_retry(void *priv)
{
    yb.retry_timer = 0;
    if (!yb_active() || (u32)priv != yb_id()) {
        return;
    }
    if (tone_get_status()) {
        yb.retry_timer = sys_timeout_add(priv, yb_retry, RETRY_MS);
        return;
    }
    yb_play();
}

static void yb_tone_end(void *priv, int flag)
{
    if ((u32)priv != yb_id() || !yb_active()) {
        return;             /* a list we replaced, or we are leaving */
    }
    if (yb.retry_timer) {
        sys_timeout_del(yb.retry_timer);
    }
    yb.retry_timer = sys_timeout_add(priv, yb_retry, RETRY_MS);
}

static void yb_set_vol(int v)
{
    int max = get_max_sys_vol();
    if (v < 1) {
        v = 1;
    }
    if (v > max) {
        v = max;
    }
    if (v == app_var.wtone_volume) {
        return;                     /* at the end of the range: no blink either */
    }
    app_var.music_volume = v;       /* saved to the VM by the SDK a few seconds later */
    app_audio_set_volume(APP_AUDIO_STATE_WTONE, v, 1);
#if SYS_DIGVOL_GROUP_EN
    /* and straight to the tone being played (its volume stage is the group member "tone_tone") */
    void *dvol = sys_digvol_group ? audio_dig_vol_group_hdl_get(sys_digvol_group, "tone_tone") : NULL;
    if (dvol) {
        audio_dig_vol_set(dvol, AUDIO_DIG_VOL_ALL_CH, v);
    }
#endif
    yb_blink();
    log_info("vol %d", v);
}

static bool yb_key(int msg)
{
    switch (msg) {
    case KEY_YB_VOL_UP:
        yb_set_vol(app_var.wtone_volume + 1);
        return true;
    case KEY_YB_VOL_DOWN:
        if (yb.pwr) {               /* not the release of the press that switched it on */
            yb_set_vol(app_var.wtone_volume - 1);
        }
        yb.pwr = 1;
        return true;
    case KEY_YB_PWR_UP:
        yb.pwr = 1;
        return true;
    case KEY_YB_PWR_LONG:
        if (yb.pwr) {
            yb.pwr = 2;
        }
        return true;
    case KEY_YB_PWR_HOLD:
        if (yb.pwr >= 2 && ++yb.pwr >= 2 + OFF_HOLDS) {
            yb.pwr = 0;
            yb_led_set(&YB_DARK);
            sys_enter_soft_poweroff(NULL);
        }
        return true;
    case KEY_YB_NEXT:
        yb.track = (yb.track + 1) % ARRAY_SIZE(yb_lists);
        log_info("track %d", yb.track);
        yb_blink();
        yb_play();
        return true;
    }
    return false;
}

/* the SDK only plays the low-battery warning with Bluetooth; play it here (the loop resumes after it) */
static void yb_device_event(struct sys_event *e)
{
    if ((u32)e->arg != DEVICE_EVENT_FROM_POWER) {
        return;
    }
    switch (e->u.dev.event) {
    case POWER_EVENT_POWER_WARNING:
        if (get_charge_online_flag()) {
            break;          /* plugged in after a warning: the SDK's one-minute reminder runs on; stay quiet */
        }
        log_info("low battery");
        yb.low_battery = 1;
        if (!yb.blink_timer) {
            yb_led_show();
        }
        tone_play_with_callback_by_name((char *)tone_table[IDEX_TONE_LOW_POWER], 1, NULL, NULL);
        break;
    case POWER_EVENT_POWER_CHARGE:
    case POWER_EVENT_POWER_NORMAL:
        if (yb.low_battery) {
            yb.low_battery = 0;
            if (!yb.blink_timer) {
                yb_led_show();
            }
        }
        break;
    }
}

static void yb_enter(void)
{
    /* the volume saved last time; the SDK's own default (half of the maximum) is too low here */
    int max = get_max_sys_vol();
    s8 saved = 0;
    int v = syscfg_read(CFG_MUSIC_VOL, &saved, 1) == 1 ? saved : 0;
    if (v < 1 || v > max) {
        v = VOL_DEFAULT < max ? VOL_DEFAULT : max;
    }
    app_var.music_volume = v;
    app_var.wtone_volume = v;

    memset(&yb, 0, sizeof(yb));
    /* still holding the System button from switching on: arm the power-off after it is let go */
    yb.pwr = gpio_read(POWER_KEY_PORT) ? 1 : 0;

    sys_key_event_filter_disable();     /* LONG and HOLD are needed (power-off, sound switch) */
    sys_key_event_enable();
    yb_led_show();
    yb_play();
}

static void yb_exit(void)
{
    if (yb.retry_timer) {
        sys_timeout_del(yb.retry_timer);
        yb.retry_timer = 0;
    }
    if (yb.blink_timer) {
        sys_timeout_del(yb.blink_timer);
        yb.blink_timer = 0;
    }
    yb_led_set(&YB_DARK);
}

/* true if the Sound button (to ground when pressed) stays down for ms; the LED is blue meanwhile */
static bool yb_sound_key_held(u32 ms)
{
    u32 port = TCFG_IOKEY_PREV_ONE_PORT;
    gpio_set_die(port, 1);
    gpio_set_pull_down(port, 0);
    gpio_set_pull_up(port, 1);
    gpio_set_direction(port, 1);
    os_time_dly(1);                     /* 10 ms for the pull-up */
    for (u32 t = 0; t < ms; t += 10) {
        if (gpio_read(port)) {
            yb_led_set(&YB_DARK);
            return false;
        }
        if (t == 0) {
            yb_led_set(&YB_BLUE);       /* keep holding */
        }
        clr_wdt();
        os_time_dly(1);
    }
    return true;
}

#if TCFG_CHARGE_ENABLE
/* Battery temperature, from the NTC on the test pad BAT_NTC, read and judged as the stock firmware
   does (README, "Charging"): PA7 high feeds a divider, PA8 reads it, and R = 470 * adc / (1024 - adc)
   is the NTC against the upper resistor (= 470). The degrees assume a 10 kOhm NTC and 47 kOhm. */
#define NTC_FEED_PORT       IO_PORTA_07
#define NTC_ADC_PORT        IO_PORTA_08
#define NTC_ADC_CH          AD_CH_PA8
#define NTC_TICK_MS         100
#define NTC_AVG             10      /* readings to a value: a value each second */
#define NTC_KEEP            2       /* values in a row before acting on them */
#define NTC_RAW_MIN         16      /* lower is no temperature: the SDK's value before the first sample is 1, or a short */
#define NTC_COLD_STOP       283     /* R at or above: about 0 C, stop charging */
#define NTC_COLD_RESUME     181     /* back at or below: about 10 C */
#define NTC_HOT_STOP        47      /* R at or below: about 45 C, stop charging */
#define NTC_HOT_RESUME      83      /* back at or above: about 30 C */
#define NTC_OVERHEAT        29      /* R at or below: about 60 C, switch off */

enum { NTC_OK, NTC_COLD, NTC_HOT, NTC_NONE };   /* NTC_NONE: no usable reading */
enum { CHG_LED_DARK, CHG_LED_RED, CHG_LED_GREEN, CHG_LED_UNSET = 0xFF };

static struct {
    u8 state;           /* NTC_xxx; charging is held off unless NTC_OK */
    u8 pending;         /* another state seen ... */
    u8 count;           /* ... this many values in a row */
    u8 hot;             /* overheat values in a row */
    u8 n, valid;        /* readings in this value, and how many of them were usable */
    u8 led;             /* CHG_LED_xxx shown while charging off (idle task) */
    u16 ticks;
    u32 sum;
} ntc;

static u8 yb_ntc_judge(u8 cur, u32 r)
{
    if (cur == NTC_COLD) {
        return r <= NTC_COLD_RESUME ? NTC_OK : NTC_COLD;
    }
    if (cur == NTC_HOT) {
        return r >= NTC_HOT_RESUME ? NTC_OK : NTC_HOT;
    }
    if (r >= NTC_COLD_STOP) {
        return NTC_COLD;
    }
    if (r <= NTC_HOT_STOP) {
        return NTC_HOT;
    }
    return NTC_OK;
}

/* once a second, from the mean of the readings */
static void yb_ntc_value(void)
{
    u32 r = 0;
    u8 next = NTC_NONE;
    if (ntc.valid * 2 >= NTC_AVG) {
        u32 raw = ntc.sum / ntc.valid;
        r = raw * 470 / (1024 - raw);
        next = yb_ntc_judge(ntc.state, r);
    }

    if (next != NTC_NONE && r <= NTC_OVERHEAT) {
        if (++ntc.hot >= NTC_KEEP) {
            log_info("battery too hot (R %d): off", r);
            charge_close();
            yb_led_set(&YB_DARK);
            power_set_soft_poweroff();
        }
    } else {
        ntc.hot = 0;
    }

    if (next == ntc.state) {
        ntc.count = 0;
        return;
    }
    if (next != ntc.pending) {
        ntc.pending = next;
        ntc.count = 0;
    }
    if (++ntc.count < NTC_KEEP) {
        return;
    }
    ntc.count = 0;
    log_info("battery temperature %d -> %d (R %d)", ntc.state, next, r);
    ntc.state = next;
    if (next == NTC_OK && get_charge_online_flag()) {
        charge_start();
    }
}

/* plugged in while off (the SDK's idle task): the LED tells the charging state */
static void yb_charge_led(void)
{
    if (app_get_curr_task() != APP_IDLE_TASK) {
        ntc.led = CHG_LED_UNSET;            /* the task in front owns the LED */
        return;
    }
    u8 led = CHG_LED_RED;
    if (!get_charge_online_flag()) {
        led = CHG_LED_DARK;
    } else if (ntc.state != NTC_OK) {
        led = (ntc.ticks / 5) & 1 ? CHG_LED_DARK : CHG_LED_RED;   /* blinking, 1 s */
    } else if (get_charge_full_flag()) {
        led = CHG_LED_GREEN;
    }
    if (led != ntc.led) {
        ntc.led = led;
        yb_led_set(led == CHG_LED_RED ? &YB_RED : led == CHG_LED_GREEN ? &YB_GREEN : &YB_DARK);
    }
}

static void yb_ntc_tick(void *priv)
{
    u32 raw = adc_get_value(NTC_ADC_CH);
    ntc.ticks++;
    if (raw >= NTC_RAW_MIN && raw < 1024) {
        ntc.sum += raw;
        ntc.valid++;
    }
    if (++ntc.n >= NTC_AVG) {
        yb_ntc_value();
        ntc.n = 0;
        ntc.valid = 0;
        ntc.sum = 0;
    }
    /* held off, but the SDK starts charging again whenever the cable is plugged in: stop it again */
    if (ntc.state != NTC_OK && get_charge_online_flag() && IS_CHARGE_EN()) {
        charge_close();
    }
    yb_charge_led();
}

static void yb_charge_init(void)
{
    gpio_set_pull_up(NTC_FEED_PORT, 0);
    gpio_set_pull_down(NTC_FEED_PORT, 0);
    gpio_direction_output(NTC_FEED_PORT, 1);
    gpio_set_die(NTC_ADC_PORT, 0);
    gpio_set_pull_up(NTC_ADC_PORT, 0);
    gpio_set_pull_down(NTC_ADC_PORT, 0);
    gpio_set_direction(NTC_ADC_PORT, 1);
    adc_add_sample_ch(NTC_ADC_CH);

    memset(&ntc, 0, sizeof(ntc));
    ntc.led = CHG_LED_UNSET;
    sys_timer_add(NULL, yb_ntc_tick, NTC_TICK_MS);  /* runs in every task, and wakes the system */
}
#endif /* TCFG_CHARGE_ENABLE */

extern void go_mask_usb_updata(void);  /* SDK, apps/common/device/usb/device/msd_upgrade.c */

/* Called at the start of app_main() (patches/), before any sound. */
void yobikomi_boot(void)
{
    if (yb_sound_key_held(UBOOT_HOLD_MS)) {
        log_info("Sound button held: USB download mode");
        /* the same entry as the SDK's forced upgrade from the PC tool: the boot ROM waits for USB */
        go_mask_usb_updata();
    }
    if ((is_reset_source(P33_VDDIO_POR_RST) || is_reset_source(P33_VDDIO_LVD_RST)) && !get_charge_online_flag()) {
        /* power came from nothing (battery connected): stay off; the System button switches on.
           With the cable in, app_main() goes on to the SDK's idle task, which charges. */
        log_info("power-on reset: off until the System button");
        power_set_soft_poweroff();
    }
#if TCFG_CHARGE_ENABLE
    yb_charge_init();
#endif
}

void app_yobikomi_task(void)
{
    int msg[32];

    log_info("enter");
    yb_enter();
    while (1) {
        app_task_get_msg(msg, ARRAY_SIZE(msg), 1);
        if (msg[0] == APP_MSG_SYS_EVENT) {
            struct sys_event *e = (struct sys_event *)(msg + 1);
            if (e->type == SYS_DEVICE_EVENT) {
                yb_device_event(e);
            }
            if (e->type != SYS_KEY_EVENT || !yb_key(e->u.key.event)) {
                app_default_event_deal(e);
            }
        }
        if (app_task_exitting()) {
            yb_exit();
            return;
        }
    }
}

#endif /* TCFG_APP_YOBIKOMI_EN */
