#pragma once
#include <Arduino.h>
#include "driver/gpio.h"

// Board: Seeed XIAO ESP32-S3 only.
#if !CONFIG_IDF_TARGET_ESP32S3
#error "This firmware is for the Seeed XIAO ESP32-S3. Set board = seeed_xiao_esp32s3 in platformio.ini."
#endif

// ============================================================
//  FEATURE FLAGS
// ============================================================
// 1 = WiFi networks (up to 5) are entered on a setup page from a phone and stored in flash.
//     The page opens at power-on when no network is saved, or when SETUP_BUTTON_PIN is held
//     at power-on, or with the two-button combo.
// 0 = use WIFI_SSID / WIFI_PASS from secrets.h.
#define ENABLE_WIFI_SETUP 1

// 1 = at power-on, if the saved WiFi can't be reached, open the setup page automatically.
//     Careful: no alerts are sent while the page is open (up to SETUP_PORTAL_TIMEOUT_S),
//     and after a power cut the router is often still starting up.
// 0 = open it only when no network is saved, or the setup button is held. (Recommended)
#define SETUP_IF_WIFI_FAILS 0

// 1 = while a computer is attached over USB, don't deep-sleep: the board stays awake so the
//     COM port stays open (buttons still work). On battery it deep-sleeps as normal.
// 0 = always deep-sleep (the COM port disappears while the board sleeps).
#define USB_KEEPS_AWAKE 1

// ============================================================
//  TEST FLAGS
// ============================================================
// 1 = BOOT button (GPIO 0) works as an extra TEST button (type 7).
// 0 = masked: ignored completely and not used for wake. Set 0 for the final build.
#define ENABLE_BOOT_BUTTON_TEST 1

// 1 = bench test with no external resistors: uses the chip's internal pull-downs
//     during sleep (draws a little more current).
// 0 = final board with the 1 MOhm pull-down resistors fitted.
#define BENCH_TEST 1

// 1 = also wake every SLEEP_TIMER_US (useful later for retrying unsent alerts).
// 0 = wake only on a button press. (A stuck button always uses the timer.)
#define ENABLE_TIMER_WAKEUP 0

// 1 = slow blink patterns, easy to watch on an LED.
// 0 = normal short beeps for the buzzer.
#define LED_TIMING 1

// 1 = show the beeps on the XIAO's own orange LED (GPIO 21) instead of BUZZER_PIN.
//     Handy on the bench with nothing wired. 0 = buzzer (or external LED) on D9.
#define USE_ONBOARD_LED 0

// ============================================================
//  PINS AND BUTTONS (XIAO ESP32-S3)
// ============================================================
// activeLow = false: GPIO to 3.3 V, 1 MOhm to GND (pressed = HIGH). The real buttons.
// activeLow = true : pressed = LOW (the BOOT button). Only ONE such entry is allowed.
//
// ORDER = PRIORITY: when several are pressed together, they are sent top to bottom.
// TYPE numbers must match ALERT_TYPES in the server's main.py.
struct ButtonDef { uint8_t pin; uint8_t type; const char* name; bool activeLow; };

// XIAO ESP32-S3 pin guide:
//   Buttons must be on GPIO 0-21 (only these can wake the chip): D0-D5, D8-D10.
//   D6/D7 (GPIO 43/44) can't wake it. ADC1 (works with WiFi on): GPIO 1-10.
//   Start-up (strapping) pins: GPIO 0 (BOOT), 3, 45, 46.
//   On the Sense version, GPIO 7, 8, 9 and 21 are shared with the SD card.
//   5V pin: no voltage when running on battery. Power the buzzer from the battery's +.
const ButtonDef BUTTONS[] = {
  {1, 1, "I need help",     false},   // D0
  {2, 3, "I'm overwhelmed", false},   // D1
  {6, 6, "I want to leave", false},   // D5
  {4, 2, "I need a break",  false},   // D3
  {5, 4, "I'm hungry",      false},   // D4
  {7, 5, "I'm okay",        false},   // D8
#if ENABLE_BOOT_BUTTON_TEST
  {0, 7, "TEST",            true},    // BOOT button, lowest priority
#endif
};

#if USE_ONBOARD_LED
const uint8_t BUZZER_PIN        = 21;     // onboard orange user LED
const bool    BUZZER_ACTIVE_LOW = true;   // it lights when the pin is LOW
#else
const uint8_t BUZZER_PIN        = 8;      // D9: buzzer via NPN (or an LED + 330 Ohm)
const bool    BUZZER_ACTIVE_LOW = false;  // HIGH = on
#endif
const uint8_t BATTERY_PIN      = 3;   // D2: ADC1, used later. GPIO 9 (D10) is better: not a strapping pin
const uint8_t SETUP_BUTTON_PIN = 6;   // D5 "I want to leave": hold it while powering on
const uint8_t COMBO_PIN_A      = 5;   // D4 "I'm hungry"
const uint8_t COMBO_PIN_B      = 7;   // D8 "I'm okay"

const uint8_t NUM_BUTTONS = sizeof(BUTTONS) / sizeof(BUTTONS[0]);

// ============================================================
//  WIFI SETUP PAGE (ENABLE_WIFI_SETUP = 1)
// ============================================================
const uint32_t SETUP_HOLD_MS          = 3000;  // how long it must be held
const uint16_t SETUP_PORTAL_TIMEOUT_S = 180;   // the setup page closes after 3 minutes

// ============================================================
//  WIFI RESET COMBO (ENABLE_WIFI_SETUP = 1)
// ============================================================
// Press BOTH of these buttons together (within COMBO_JOIN_MS) and hold:
//   5 s  -> 3 blinks. Let go: the setup page opens (add a network, or update a password).
//   10 s -> 1 long blink. ALL saved networks are erased, then the setup page opens.
// Released before 5 s = two ordinary presses, both alerts are sent.
// Use two low-priority buttons: their alerts wait while both are held.
const uint32_t COMBO_JOIN_MS        = 500;     // max gap between pressing the two buttons
const uint32_t COMBO_SETUP_HOLD_MS  = 5000;    // hold this long for the setup page
const uint32_t COMBO_ERASE_HOLD_MS  = 10000;   // hold this long to erase all saved networks

// ============================================================
//  WAKE PAIR: wake the board without sending an alert
// ============================================================
// Press BOTH of these together (within COMBO_JOIN_MS) and hold for WAKE_PAIR_HOLD_MS:
//   4 blinks. The board wakes (or stays awake) and sends NOTHING.
//   It goes back to sleep after AWAKE_WINDOW_MS, as usual.
// Let go sooner = two ordinary presses: both alerts are sent, so a quick panicked press
// of both buttons is never lost.
// 1 = on, 0 = off (the two buttons then behave like any other buttons).
#define ENABLE_WAKE_PAIR 1
const uint8_t  WAKE_PAIR_PIN_A   = 1;      // D0 "I need help"
const uint8_t  WAKE_PAIR_PIN_B   = 2;      // D1 "I'm overwhelmed"
const uint32_t WAKE_PAIR_HOLD_MS = 2000;   // how long both must be held (0 = any press of both)

// ============================================================
//  SERVER
// ============================================================
const char* const DEVICE_ID  = "dev1";
// Where alerts go, in this order: address typed on the setup page for this network,
// then "server=" in /config.txt, then this. Set to "" to disable this last resort.
const char* const SERVER_URL = "http://192.168.100.78:8000/api/alert";
const uint32_t    WIFI_TIMEOUT_MS = 15000;
const uint16_t    TEST_BATTERY_MV = 3900;   // placeholder until the battery divider exists

// ============================================================
//  TIMING (ms)
// ============================================================
const uint16_t DEBOUNCE_MS     = 40;      // button filtering, not feedback
const uint16_t SERIAL_WAIT_MS  = 2000;    // power-on only: wait this long for the COM port to open
                                          // (0 = don't wait). Wakes from sleep never wait.

#if LED_TIMING
const uint16_t BEEP_SHORT_MS    = 300;
const uint16_t BEEP_LONG_MS     = 1500;
const uint16_t BEEP_GAP_MS      = 300;
#else
const uint16_t BEEP_SHORT_MS    = 100;
const uint16_t BEEP_LONG_MS     = 600;
const uint16_t BEEP_GAP_MS      = 120;
#endif

// ============================================================
//  SLEEP
// ============================================================
const uint32_t AWAKE_WINDOW_MS     = LED_TIMING ? 5000 : 3000;  // stay awake this long after the last activity
const uint32_t RELEASE_WAIT_MS     = 3000;    // max wait for buttons to be released before sleeping
const uint64_t SLEEP_TIMER_US      = 30ULL * 1000000ULL;   // timer wake interval (if enabled)
const uint32_t STUCK_RECHECK_MIN_S = 30;      // first re-check of a stuck button
const uint32_t STUCK_RECHECK_MAX_S = 600;     // longest gap (10 min) while it stays stuck
const uint32_t MAX_AWAKE_MS        = 60000;   // safety cap: never stay awake longer than 60 s
                                              // (except on the setup page, or with USB_KEEPS_AWAKE)

// ============================================================
//  ALERTS
// ============================================================
// The same button again within this many seconds after a CONFIRMED send:
// one short beep, not sent again. 0 = send every press.
const uint32_t ALERT_COOLDOWN_S    = 30;