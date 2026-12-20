# usbkey.py - JieLi USB_KEY sender for the KALLSUP (JL7016C8 / BR28), Raspberry Pi Pico (RP2040), MicroPython
#
# Puts the chip's boot ROM into its USB download mode (UBOOT) at power-on, so its flash can be
# read and written over USB. Used by flash/kallsup-flash (dump, and write/verify without --no-key).
#
# Wiring (GND common, both data lines through 100 ohm; see docs/flashing.md):
#   GP6 --[100R]-- USB_DP1 (D+)     GP7 --[100R]-- USB_DM1 (D-)     GND -- GND1
#   GP8 --[10k]--  VCC_BAT (power-on sense: the key starts the moment the battery is connected)
# The computer's USB cable (D+, D-, GND; not VBUS) goes to the same pads.
#
# USB_KEY (kagaimiq/jielie, isp/usb/usb-key): 0x16EF, MSB first, repeated; clock on D+ (latched
# on the rising edge), data on D-. swapped=True puts the clock on D-.
#
# After the key the chip pulls D+ up (1.5k) and times falling edges on D+, expecting SOFs 1 ms
# apart, to calibrate its PLL. Any other edge in that window (our key clock, bus noise) gives it
# a wrong clock and it falls back to the flash firmware. So:
#  - the clock is driven high but only *released* for its low half; D+ is sampled at the end of
#    every low half, and the first high sample stops the key at once (no further edges from us),
#  - a short check (~0.1 ms, then ~3 ms) confirms the pullup is really there (not a glitch; else the key resumes),
#  - with sof=True, PIO then sends 1 us low pulses exactly 1.000 ms apart ("SOF emulation", as
#    kagaimiq suggests) until the chip drops its pullup, and lets go before the host's 100 ms
#    connect debounce. kallsup-flash uses sof=False: the host's own SOFs do it.
#
# Never send the key to an unpowered chip: it gets powered through its ESD diodes, half-starts
# and answers with false ACKs. arm(trigger=8) waits for VCC_BAT and releases the lines whenever
# the power drops.
#
# By hand:
#   mpremote cp usbkey.py :usbkey.py
#   mpremote exec "import usbkey; usbkey.arm(5, sof=False, trigger=8)"
#
# SPDX-License-Identifier: MIT

import machine, micropython, rp2, sys, time
from machine import Pin

if 'RP2040' not in sys.implementation._machine:
    raise SystemExit('usbkey.py: RP2040 only (it uses RP2040 SIO register addresses)')

DP, DM = 6, 7
KEY = 0x16EF

_SIO = 0xD0000000
_IN, _OUT_SET, _OUT_CLR = _SIO + 0x04, _SIO + 0x14, _SIO + 0x18
_OE_SET, _OE_CLR = _SIO + 0x24, _SIO + 0x28
_MDP, _MDM = 1 << DP, 1 << DM


def _pins_sio():
    # SIO function, input, *no* pulls (RP2040 pads default to a pulldown)
    Pin(DP, Pin.IN, pull=None)
    Pin(DM, Pin.IN, pull=None)


_pins_sio()

try:
    _led = Pin('LED', Pin.OUT, value=0)
except Exception:
    _led = None


def _set_led(v):
    if _led is not None:
        _led.value(v)


def release():
    machine.mem32[_OE_CLR] = _MDP | _MDM


@rp2.asm_pio(set_init=rp2.PIO.IN_LOW)
def _sof_prog():
    # at 1 MHz: 1 + 1 + 1 + 31*32 + 5 = 1000 cycles = one 1 us low pulse every 1.000 ms
    wrap_target()
    set(pindirs, 1)              # drive low: a SOF-like falling edge
    set(pindirs, 0)              # release: the chip's pullup takes D+ back up
    set(x, 30)
    label("wait")
    jmp(x_dec, "wait") [31]
    nop() [4]
    wrap()


@micropython.native
def _send(t_end, half, swapped, pmask, pdeb):
    """Send keys until ticks_ms deadline t_end. Returns (keys, why): 0 deadline,
    1 D+ read high while released, 2 the power-sense GPIO (pmask, 0 = none) stayed low.
    Power is checked every bit; it counts as gone only after pdeb low samples in a row
    (a few ms), so a flickering sense wire (2026-12-20: GP8 dropped 4 times in the first
    40 ms with the battery firmly in, and the ROM's key window was missed) does not stop the
    key, while a real unplug still gets the lines released within those few ms."""
    m = machine.mem32
    low = 0
    clk = _MDM if swapped else _MDP
    dat = _MDP if swapped else _MDM
    keys = 0
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        for i in range(15, -1, -1):
            if (KEY >> i) & 1:
                m[_OUT_SET] = dat
            else:
                m[_OUT_CLR] = dat
            m[_OE_SET] = dat
            m[_OE_CLR] = clk                 # clock low half: released, pulldowns take it low
            time.sleep_us(half)
            v = m[_IN]
            if pmask:
                if v & pmask:
                    low = 0
                else:
                    low += 1
                    if low >= pdeb:
                        m[_OE_CLR] = _MDP | _MDM     # power gone: let go
                        return keys, 2
            if not swapped and (v & _MDP):
                m[_OE_CLR] = _MDP | _MDM     # stop right here: no more edges from us
                return keys, 1
            m[_OUT_SET] = clk
            m[_OE_SET] = clk                 # rising edge: chip latches the data bit
            time.sleep_us(half)
        keys += 1
        m[_OE_CLR] = _MDP | _MDM             # gap: release both, look at D+
        time.sleep_us(4 * half)
        v = m[_IN]
        if v & _MDP:
            return keys, 1
    m[_OE_CLR] = _MDP | _MDM
    return keys, 0


@micropython.native
def _wait_high(mask, t_end):
    """Busy-wait until a GPIO in mask reads high (True) or the ticks_ms deadline passes (False)."""
    m = machine.mem32
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        if m[_IN] & mask:
            return True
    return False


@micropython.native
def _confirm(n, step):
    """Lines released: how many of n samples (step us apart) see D+ high."""
    m = machine.mem32
    hi = 0
    for _ in range(n):
        if m[_IN] & _MDP:
            hi += 1
        time.sleep_us(step)
    return hi


def _sof_emulate(max_ms=80):
    """1 ms pulses on D+ until the chip drops its pullup. Returns (ms, pulses_done, dropped)."""
    sm = rp2.StateMachine(0, _sof_prog, freq=1_000_000, set_base=Pin(DP))
    m = machine.mem32
    t0 = time.ticks_us()
    sm.active(1)
    lows = 0
    dropped = False
    try:
        while time.ticks_diff(time.ticks_us(), t0) < max_ms * 1000:
            if m[_IN] & _MDP:
                lows = 0
            else:
                lows += 1
                if lows >= 6:            # ~300 us low: not one of our 1 us pulses
                    dropped = True
                    break
            time.sleep_us(50)
    finally:
        sm.active(0)
        _pins_sio()                      # back to SIO, released
    us = time.ticks_diff(time.ticks_us(), t0)
    return us // 1000, us // 1000, dropped


def _timeline(ms=3000, step_us=200, cap=60, pmask=0):
    """D+ levels: list of (level, duration_ms). With pmask (power-sense GPIO) the level is
    D+ | power << 1, so a power drop after the key shows up too."""
    m = machine.mem32

    def rd():
        v = m[_IN]
        return (1 if v & _MDP else 0) | (2 if pmask and (v & pmask) else 0)

    out = []
    t0 = time.ticks_us()
    last = rd()
    since = t0
    while time.ticks_diff(time.ticks_us(), t0) < ms * 1000 and len(out) < cap:
        v = rd()
        if v != last:
            now = time.ticks_us()
            out.append((last, time.ticks_diff(now, since) // 1000))
            last, since = v, now
        time.sleep_us(step_us)
    out.append((last, time.ticks_diff(time.ticks_us(), since) // 1000))
    return out


def _print_tl(tl, pmask):
    for lvl, dur in tl:
        if pmask:
            print('  D+=%d power=%d for %d ms' % (lvl & 1, lvl >> 1, dur))
        else:
            print('  D+=%d for %d ms' % (lvl, dur))


def watch(ms=20000, trigger=8, cap=200):
    """Listen only (both lines released, no pulls, nothing driven): LED on for ms, then print
    when D+ (and the power-sense GPIO) changed, in ms since the LED lit. A level has to hold
    for 3 samples (~0.6 ms) to count, so USB packets/SOFs on a running bus are not listed.
    In soft-off D+ is low; the stock app and UBOOT both pull it up once they run."""
    _pins_sio()
    release()
    pmask = (1 << trigger) if trigger is not None else 0
    if pmask:
        Pin(trigger, Pin.IN, Pin.PULL_DOWN)
    m = machine.mem32

    def rd():
        v = m[_IN]
        return (1 if v & _MDP else 0) | (2 if pmask and (v & pmask) else 0)

    ev = []
    _set_led(1)
    t0 = time.ticks_us()
    last = rd()
    ev.append((0, last))
    cand, n = last, 0
    try:
        while time.ticks_diff(time.ticks_us(), t0) < ms * 1000 and len(ev) < cap:
            v = rd()
            if v == last:
                n = 0
            elif v == cand:
                n += 1
                if n >= 3:
                    ev.append((time.ticks_diff(time.ticks_us(), t0) // 1000, v))
                    last, n = v, 0
            else:
                cand, n = v, 1
            time.sleep_us(200)
    finally:
        _set_led(0)
    print('watched %d ms from the moment the LED lit%s:' % (
        time.ticks_diff(time.ticks_us(), t0) // 1000, ' (event cap reached)' if len(ev) >= cap else ''))
    for t, v in ev:
        print('  %6d ms  D+=%d%s' % (t, v & 1, (' power=%d' % (v >> 1)) if pmask else ''))
    return ev


def probe(ms=1000, pullup=False):
    """Release both lines and report how often each reads high.
    pullup=True turns on the RP2040's weak (~50k) pullups: a line that still reads low then has
    a real pulldown on it (the host's 15k), i.e. the host is wired to that line."""
    release()
    if pullup:
        Pin(DP, Pin.IN, Pin.PULL_UP)
        Pin(DM, Pin.IN, Pin.PULL_UP)
        time.sleep_ms(2)
    try:
        m = machine.mem32
        n = dp = dm = 0
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < ms:
            v = m[_IN]
            dp += 1 if v & _MDP else 0
            dm += 1 if v & _MDM else 0
            n += 1
            time.sleep_us(100)
        print('probe %d ms%s: D+ high %d%%, D- high %d%%'
              % (ms, ' (weak pullups on)' if pullup else '', dp * 100 // n, dm * 100 // n))
    finally:
        _pins_sio()


def arm(seconds=15, half=10, swapped=False, sof=True, pulldown=False, trigger=None, wait=30, pdeb=150):
    """trigger=<GPIO>: keep the lines released (no back-powering of an unpowered chip) and start
    the key only when that GPIO goes high - wire VCC_BAT --[10k]-- GPIO, then plug the battery in.
    The key then runs for `seconds` from that moment. pdeb: how many low samples in a row (one
    per key bit, ~20-30 us) count as "power gone"; 1 = the old behaviour (any single low sample)."""
    _pins_sio()
    if pulldown:   # stand-in for the host's 15k pulldowns when the host side is unplugged
        Pin(DP, Pin.IN, Pin.PULL_DOWN)
        Pin(DM, Pin.IN, Pin.PULL_DOWN)
    release()
    time.sleep_us(50)
    if machine.mem32[_IN] & _MDP:
        print('ABORT: D+ already reads high (KALLSUP still on? its firmware pulls D+ up). Switch it off first.')
        return False
    if trigger is not None:
        tp = Pin(trigger, Pin.IN, Pin.PULL_DOWN)
        if tp.value():
            print('ABORT: trigger GP%d is already high (battery still connected?). Unplug it first.' % trigger)
            return False
        print('WAITING up to %d s for GP%d (VCC_BAT) to go high: plug the battery in now' % (wait, trigger))
        _set_led(1)
        if not _wait_high(1 << trigger, time.ticks_add(time.ticks_ms(), wait * 1000)):
            _set_led(0)
            print('TIMEOUT: no power seen on GP%d' % trigger)
            return False
    print('KEY START: %d s, half %d us, clock on %s%s'
          % (seconds, half, 'D- (swapped)' if swapped else 'D+',
             ' (power detected)' if trigger is not None else ' -> switch the KALLSUP ON now'))
    _set_led(1)
    t_end = time.ticks_add(time.ticks_ms(), seconds * 1000)
    pmask = (1 << trigger) if trigger is not None else 0
    keys = glitches = drops = 0
    drop_at = []                             # ms after start of each power loss (first few)
    t0 = time.ticks_ms()
    gbuckets = [0] * (seconds * 2 + 1)       # glitches per 500 ms, for diagnosis
    gmax = [0] * (seconds * 2 + 1)           # best confirm score (of 20) per bucket
    acked = False
    t_ack = 0
    try:
        while time.ticks_diff(t_end, time.ticks_ms()) > 0:
            k, why = _send(t_end, half, swapped, pmask, pdeb)
            keys += k
            if why == 0:
                break
            if why == 2:                     # connector bounce or unplug: wait for power again
                drops += 1
                if len(drop_at) < 8:
                    drop_at.append(time.ticks_diff(time.ticks_ms(), t0))
                if not _wait_high(pmask, t_end):
                    break
                continue
            t_hit = time.ticks_ms()
            hi = _confirm(20, 5)             # ~100 us, lines released
            if hi >= 18:
                # a real ACK stays up for 100+ ms; right at power-on D+ can read high for
                # a moment too (seen 2026-12-18: "ACK" with 0 keys sent, then a normal boot)
                hi2 = _confirm(60, 50)       # ~3 ms more
                if hi2 >= 57:
                    acked = True
                    t_ack = t_hit
                    break
                hi = min(hi, hi2 * 20 // 60)
            glitches += 1                    # not a steady pullup: carry on with the key
            b = (seconds * 1000 - time.ticks_diff(t_end, t_hit)) // 500
            if 0 <= b < len(gbuckets):
                gbuckets[b] += 1
                if hi > gmax[b]:
                    gmax[b] = hi
    finally:
        release()
        if pulldown:
            _pins_sio()

    sof_res = None
    if acked and sof:
        sof_res = _sof_emulate()
    _set_led(0)

    print('%d keys sent, %d glitch(es) ignored, lines released' % (keys, glitches))
    if drops:
        print('power on GP%d stayed low for %d+ samples %d time(s) during the key, at %s ms (connector bounce?); '
              'lines released each time' % (trigger, pdeb, drops, drop_at))
    elif trigger is not None:
        print('power on GP%d stayed up for the whole key' % trigger)
    if glitches:
        print('glitches per 500 ms (t: count/best confirm of 20): ' + ', '.join(
            '%.1fs:%d/%d' % (i / 2, c, gmax[i]) for i, c in enumerate(gbuckets) if c))
    if not acked:
        print('TIMEOUT: no steady D+ pullup. Try switching on earlier/later, swapped=True, or half=25.')
        print('D+ in the 3 s after the key:')
        _print_tl(_timeline(pmask=pmask), pmask)
        return False
    print('ACK at %d ms after start: D+ pulled up by the chip (UBOOT waiting for SOFs)'
          % (seconds * 1000 - time.ticks_diff(t_end, t_ack)))
    if sof_res is not None:
        ms, pulses, dropped = sof_res
        print('SOF emulation: %d ms (~%d pulses), chip %s its pullup'
              % (ms, pulses, 'dropped' if dropped else 'did NOT drop'))
    print('D+ afterwards:')
    _print_tl(_timeline(pmask=pmask), pmask)
    print('Now look for a 4c4a USB device on the computer.')
    return True
