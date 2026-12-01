#include <Arduino.h>
#include <Preferences.h>
#include <time.h>
#include "esp_sleep.h"
#include "driver/rtc_io.h"
#include "esp_arduino_version.h"
#if ESP_ARDUINO_VERSION_MAJOR < 3
#include "soc/usb_serial_jtag_struct.h"   // core 2.x: USB frame counter, see usbHostPresent()
#endif
#include "config.h"
#include "wifi_network.h"

// ---------- Debounce state: one entry per button ----------
bool          lastReading[NUM_BUTTONS];   // raw "is pressed" from the previous pass
bool          stableState[NUM_BUTTONS];   // debounced "is pressed"
unsigned long lastChangeMs[NUM_BUTTONS];  // when the raw state last changed

// ---------- Kept in RTC memory: survives deep sleep, cleared at power-on ----------
RTC_DATA_ATTR uint32_t bootCount     = 0;
RTC_DATA_ATTR uint32_t stuckRecheckS = 0;    // grows while a button stays stuck (0 = none stuck)
RTC_DATA_ATTR uint64_t stuckMask     = 0;    // pins that were held (stuck) when we last went to sleep
RTC_DATA_ATTR time_t   lastSentAt[8] = {0};  // per alert type (types 0-7): last confirmed send time

esp_sleep_wakeup_cause_t wakeCause;
unsigned long lastActivityMs = 0;

// ---------- Buzzer / LED ----------
// Buzzer via NPN (or external LED): HIGH = on. Onboard LED (USE_ONBOARD_LED): LOW = on.
const uint8_t BUZZER_ON  = BUZZER_ACTIVE_LOW ? LOW  : HIGH;
const uint8_t BUZZER_OFF = BUZZER_ACTIVE_LOW ? HIGH : LOW;

void beep(uint16_t ms) {
  digitalWrite(BUZZER_PIN, BUZZER_ON);
  delay(ms);
  digitalWrite(BUZZER_PIN, BUZZER_OFF);
}

void beepTimes(uint8_t n) {
  for (uint8_t i = 0; i < n; i++) {
    beep(BEEP_SHORT_MS);
    if (i < n - 1) delay(BEEP_GAP_MS);
  }
}

// ---------- USB ----------
// True while a computer is attached over USB. The XIAO's COM port is the ESP32-S3's own USB,
// which switches off in deep sleep. A phone charger or power bank doesn't count as a computer.
bool usbHostPresent() {
#if ARDUINO_USB_CDC_ON_BOOT && ARDUINO_USB_MODE
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  return Serial.isPlugged();     // USB Serial/JTAG (XIAO default): the computer is talking to it
#else
  // Core 2.x has no isPlugged(). A computer sends a USB frame every 1 ms:
  // if the frame counter moves, one is attached.
  uint32_t f = USB_SERIAL_JTAG.fram_num.sof_frame_index;
  delay(3);
  return USB_SERIAL_JTAG.fram_num.sof_frame_index != f;
#endif
#elif ARDUINO_USB_CDC_ON_BOOT
  return (bool)Serial;           // TinyUSB CDC: a terminal has the port open
#else
  return false;                  // Serial isn't on USB in this build
#endif
}

// Called instead of deep sleep while a computer is attached (USB_KEEPS_AWAKE = 1):
// stays awake so the COM port stays open. Buttons keep working; WiFi is switched off.
// Unplug USB and the next idle period deep-sleeps as normal.
void stayAwakeForUsb() {
  static bool announced = false;
  wifiOff();
  if (!announced) {
    Serial.println("USB connected: staying awake instead of deep sleep (COM port stays open)");
    announced = true;
  }
}

// ---------- Buttons ----------
// True if button i is physically pressed right now (handles both polarities).
bool isPressed(uint8_t i) {
  return digitalRead(BUTTONS[i].pin) == (BUTTONS[i].activeLow ? LOW : HIGH);
}

bool anyButtonHeld() {
  for (uint8_t i = 0; i < NUM_BUTTONS; i++)
    if (isPressed(i)) return true;
  return false;
}

// Call every pass of loop(). Returns a bit mask of buttons that were just pressed:
// bit i set = BUTTONS[i]. Several buttons can be reported in the same pass.
uint16_t checkButtons() {
  uint16_t pressed = 0;

  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {
    bool reading = isPressed(i);

    // 1. Raw state changed? Restart the timer.
    if (reading != lastReading[i]) {
      lastChangeMs[i] = millis();
      lastReading[i]  = reading;
    }

    // 2. Steady longer than DEBOUNCE_MS and different from the accepted state?
    if ((millis() - lastChangeMs[i]) > DEBOUNCE_MS && reading != stableState[i]) {
      stableState[i] = reading;
      if (stableState[i]) pressed |= (1u << i);   // newly pressed
    }
  }
  return pressed;
}

// ---------- Event number ----------
// Saved in flash so it never repeats, even after a power loss.
uint32_t nextEventSeq() {
  Preferences p;
  p.begin("distress", false);
  uint32_t s = p.getUInt("seq", 0) + 1;
  p.putUInt("seq", s);
  p.end();
  return s;
}

// ---------- Alert ----------
void handleAlert(const ButtonDef& b) {
  time_t now = time(nullptr);

  // Same button already confirmed very recently: acknowledge the press, but don't send it again.
  if (ALERT_COOLDOWN_S > 0 && lastSentAt[b.type] != 0 &&
      (now - lastSentAt[b.type]) < (time_t)ALERT_COOLDOWN_S) {
    Serial.printf("ALERT: %s again within %lu s of the last one: not resent\n",
                  b.name, (unsigned long)ALERT_COOLDOWN_S);
    beep(BEEP_SHORT_MS);                              // 1 beep: press noted
    lastActivityMs = millis();
    return;
  }

  Serial.printf("ALERT: %s (type %u)\n", b.name, b.type);
  beep(BEEP_SHORT_MS);                                // 1 beep: button registered

  uint32_t seq = nextEventSeq();
  if (sendAlert(seq, b.type, TEST_BATTERY_MV) == 200) {   // joins WiFi, finds the server, sends
    lastSentAt[b.type] = now;                         // cooldown starts only after a confirmed send
    beepTimes(2);                                     // 2 beeps: server confirmed
  } else {
    beep(BEEP_LONG_MS);                               // 1 long beep: failed
  }
  lastActivityMs = millis();                          // WiFi stays on until goToSleep()
}

// ---------- Wake ----------
void printWakeReason() {
  switch (wakeCause) {
    case ESP_SLEEP_WAKEUP_EXT0:  Serial.println("test button (EXT0)"); break;
    case ESP_SLEEP_WAKEUP_EXT1:  Serial.println("button (EXT1)");      break;
    case ESP_SLEEP_WAKEUP_TIMER: Serial.println("timer");              break;
    default:                     Serial.println("power-on / reset");
  }
}

// Bit mask of the button pins that woke us (bit n = GPIO n).
// The hardware latches them, so this works even after a very quick tap.
uint64_t wakePinMask() {
  if (wakeCause == ESP_SLEEP_WAKEUP_EXT1) return esp_sleep_get_ext1_wakeup_status();
  if (wakeCause == ESP_SLEEP_WAKEUP_EXT0) {
    for (uint8_t i = 0; i < NUM_BUTTONS; i++)
      if (BUTTONS[i].activeLow) return 1ULL << BUTTONS[i].pin;
  }
  return 0;
}

// ---------- Sleep ----------
void goToSleep() {
  // 1. Give a held button a chance to be released, while still watching for NEW presses.
  unsigned long t0 = millis();
  while (anyButtonHeld() && (millis() - t0) < RELEASE_WAIT_MS) {
    uint16_t presses = checkButtons();
    if (presses) {                                    // someone pressed another button: send it
      for (uint8_t i = 0; i < NUM_BUTTONS; i++)       // priority order
        if (presses & (1u << i)) handleAlert(BUTTONS[i]);
      return;                                         // back to loop(); sleep is tried again later
    }
    delay(10);
  }

  wifiOff();                                          // radio off before sleeping

  // 2. Arm every button that is NOT held. A held one would wake us instantly, so leave it out.
  uint64_t wakeMask = 0;     // active-HIGH buttons
  int lowPin = -1;           // active-LOW test button
  stuckMask = 0;
  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {
    uint64_t bit = 1ULL << BUTTONS[i].pin;
    if (isPressed(i)) {
      stuckMask |= bit;
      Serial.printf("Button '%s' still held: ignored until released\n", BUTTONS[i].name);
      continue;
    }
    if (BUTTONS[i].activeLow) lowPin = BUTTONS[i].pin;
    else                      wakeMask |= bit;
  }

  // 3. Timer: re-check a stuck button, waiting twice as long each time it is still stuck.
  if (stuckMask) {
    uint32_t next = stuckRecheckS ? stuckRecheckS * 2 : STUCK_RECHECK_MIN_S;
    if (next > STUCK_RECHECK_MAX_S) next = STUCK_RECHECK_MAX_S;
    stuckRecheckS = next;
    esp_sleep_enable_timer_wakeup((uint64_t)stuckRecheckS * 1000000ULL);
    Serial.printf("Re-checking in %lu s\n", (unsigned long)stuckRecheckS);
  } else {
    stuckRecheckS = 0;
    if (ENABLE_TIMER_WAKEUP) esp_sleep_enable_timer_wakeup(SLEEP_TIMER_US);
  }

  Serial.println("Going to deep sleep...");
  if (usbHostPresent()) Serial.flush();   // flush() can hang forever with no computer attached
  digitalWrite(BUZZER_PIN, BUZZER_OFF);
  gpio_hold_en((gpio_num_t)BUZZER_PIN);    // keep the buzzer pin OFF through deep sleep
  gpio_deep_sleep_hold_en();               // (so no pull-down resistor is needed on it)

#if BENCH_TEST || ENABLE_BOOT_BUTTON_TEST
  esp_sleep_pd_config(ESP_PD_DOMAIN_RTC_PERIPH, ESP_PD_OPTION_ON);   // keep RTC pull resistors alive
#endif
#if BENCH_TEST
  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {                     // internal pull-downs (no resistors)
    if (BUTTONS[i].activeLow) continue;
    rtc_gpio_pullup_dis((gpio_num_t)BUTTONS[i].pin);
    rtc_gpio_pulldown_en((gpio_num_t)BUTTONS[i].pin);
  }
#endif
  if (lowPin >= 0) {
    rtc_gpio_pullup_en((gpio_num_t)lowPin);
    rtc_gpio_pulldown_dis((gpio_num_t)lowPin);
    esp_sleep_enable_ext0_wakeup((gpio_num_t)lowPin, 0);          // BOOT: wake when it goes LOW
  }
  if (wakeMask) esp_sleep_enable_ext1_wakeup(wakeMask, ESP_EXT1_WAKEUP_ANY_HIGH);

  esp_deep_sleep_start();         // never returns
}

#if ENABLE_WIFI_SETUP
// True if the setup button is held continuously for SETUP_HOLD_MS.
bool setupButtonHeld() {
  uint32_t t0 = millis();
  while (millis() - t0 < SETUP_HOLD_MS) {
    if (digitalRead(SETUP_BUTTON_PIN) != HIGH) return false;   // let go early
    delay(20);
  }
  return true;
}
#endif


// ---------- Two buttons pressed together (shared by the wake pair and the WiFi combo) ----------
// Bit (in the checkButtons() mask) of the button on this pin; 0 if no button uses it.
uint16_t buttonBit(uint8_t pin) {
  for (uint8_t i = 0; i < NUM_BUTTONS; i++)
    if (BUTTONS[i].pin == pin) return 1u << i;
  return 0;
}

bool pairHeld(uint8_t a, uint8_t b) {
  return digitalRead(a) == HIGH && digitalRead(b) == HIGH;
}

// One button of the pair was just pressed: wait briefly to see if the other one joins it.
bool pairStarting(uint8_t a, uint8_t b) {
  uint32_t t0 = millis();
  while (millis() - t0 < COMBO_JOIN_MS) {
    if (pairHeld(a, b)) return true;
    if (digitalRead(a) == LOW && digitalRead(b) == LOW) return false;   // let go
    delay(10);
  }
  return false;
}

// Buttons in bits that are still held must not be reported again as new presses.
void resyncButtons(uint16_t bits) {
  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {
    if (!(bits & (1u << i))) continue;
    lastReading[i]  = isPressed(i);
    stableState[i]  = lastReading[i];
    lastChangeMs[i] = millis();
  }
}

#if ENABLE_WAKE_PAIR
// ---------- Wake pair: wake (or stay awake) without sending an alert ----------
// Takes the buttons just pressed (bit mask) and returns the ones to send as alerts.
// Both pair buttons held for WAKE_PAIR_HOLD_MS: both are removed, nothing is sent.
// Let go sooner: both are kept, so both alerts go out (a panicked press is never lost).
uint16_t handleWakePair(uint16_t presses) {
  uint16_t pairBits = buttonBit(WAKE_PAIR_PIN_A) | buttonBit(WAKE_PAIR_PIN_B);
  if (!(presses & pairBits) || !pairStarting(WAKE_PAIR_PIN_A, WAKE_PAIR_PIN_B))
    return presses;                                        // not the pair

  bool wakeOnly = true;
  uint32_t t0 = millis();
  while (millis() - t0 < WAKE_PAIR_HOLD_MS) {
    if (!pairHeld(WAKE_PAIR_PIN_A, WAKE_PAIR_PIN_B)) { wakeOnly = false; break; }
    delay(20);
  }

  if (wakeOnly) {
    presses &= ~pairBits;                                  // nothing is sent
    Serial.println("Wake pair: awake, no alert sent");
    beepTimes(4);                                          // 4 blinks: awake, nothing sent
  } else {
    presses |= pairBits;                                   // let go early: send both
  }
  resyncButtons(pairBits);
  lastActivityMs = millis();                               // sleep timer starts from here
  return presses;
}
#endif  // ENABLE_WAKE_PAIR

#if ENABLE_WIFI_SETUP
// ---------- WiFi reset combo: hold two buttons together ----------
enum ComboAction { COMBO_NONE, COMBO_SETUP, COMBO_ERASE };

bool comboHeld()     { return pairHeld(COMBO_PIN_A, COMBO_PIN_B); }
bool comboStarting() { return pairStarting(COMBO_PIN_A, COMBO_PIN_B); }

// Both combo buttons are held: time it. Let go before COMBO_SETUP_HOLD_MS = ordinary presses.
ComboAction measureCombo() {
  uint32_t t0 = millis();
  bool setupReached = false;
  Serial.println("Combo: both buttons held...");
  while (comboHeld()) {
    uint32_t held = millis() - t0;
    if (!setupReached && held >= COMBO_SETUP_HOLD_MS) {
      setupReached = true;
      Serial.println("Combo: let go now for the setup page, or keep holding to erase all WiFi");
      beepTimes(3);                                        // 3 blinks: setup
    }
    if (held >= COMBO_ERASE_HOLD_MS) {
      beep(BEEP_LONG_MS);                                  // 1 long blink: erase
      return COMBO_ERASE;
    }
    delay(20);
  }
  return setupReached ? COMBO_SETUP : COMBO_NONE;
}

// Erase all networks (if asked), then open the setup page.
void runCombo(ComboAction action) {
  wifiOff();
  if (action == COMBO_ERASE) {
    forgetAllNetworks();
    Serial.println("Combo: all saved WiFi networks erased");
  }
  if (runSetupPortal(SETUP_PORTAL_TIMEOUT_S)) beepTimes(2);
  else                                        beep(BEEP_LONG_MS);
  wifiOff();
  lastActivityMs = millis();
}

// Takes the buttons just pressed (bit mask) and returns the ones to send as alerts.
// Combo held 5 s or more: the two combo buttons are removed and the setup page runs.
// Both pressed but let go early: both are kept, so both alerts go out.
uint16_t handleCombo(uint16_t presses) {
  uint16_t comboBits = buttonBit(COMBO_PIN_A) | buttonBit(COMBO_PIN_B);
  if (!(presses & comboBits) || !comboStarting()) return presses;   // not a combo

  ComboAction action = measureCombo();
  if (action == COMBO_NONE) {
    presses |= comboBits;                                  // short press of both: send both
  } else {
    presses &= ~comboBits;                                 // used for setup: no alerts
    runCombo(action);
  }
  resyncButtons(comboBits);                                // still held = not new presses
  return presses;
}
#endif  // ENABLE_WIFI_SETUP
// ---------- Setup: runs once per wake ----------
void setup() {
  setCpuFrequencyMhz(80);                  // saves power, still enough for WiFi
  Serial.begin(115200);

  gpio_hold_dis((gpio_num_t)BUZZER_PIN);   // release the sleep hold, or the buzzer can't sound
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, BUZZER_OFF);
  

  wakeCause = esp_sleep_get_wakeup_cause();
  uint64_t woke    = wakePinMask();                     // buttons that woke us (sent below)
  bool     powerOn = (wakeCause == ESP_SLEEP_WAKEUP_UNDEFINED);

  // Power-on only: give the computer a moment to open the COM port so the first lines aren't
  // lost. Wakes from sleep never wait: an alert must go out quickly.
  if (powerOn) {
    uint32_t t0 = millis();
    while (!Serial && millis() - t0 < SERIAL_WAIT_MS) delay(10);
  }
#if ARDUINO_USB_CDC_ON_BOOT
  // No computer attached (on battery): printing must never wait for one, or every wake gets
  // slower (core 2.x can even hang). With a computer attached, the normal timeout keeps logs whole.
  if (!usbHostPresent()) Serial.setTxTimeoutMs(0);
#endif

  Serial.printf("Chip: %s rev %d\n", ESP.getChipModel(), ESP.getChipRevision());
  Serial.printf("Test (BOOT) button: %s\n", ENABLE_BOOT_BUTTON_TEST ? "ENABLED" : "masked");
  Serial.printf("Timer wake: %s\n", ENABLE_TIMER_WAKEUP ? "ENABLED" : "disabled");
  Serial.printf("Wake pair (wake, no alert): %s\n", ENABLE_WAKE_PAIR ? "ENABLED" : "off");
  Serial.printf("Deep sleep with USB attached: %s\n", USB_KEEPS_AWAKE ? "skipped (COM port stays open)" : "yes");
#if ENABLE_WIFI_SETUP
  Serial.printf("WiFi: setup page enabled, %u network(s) saved\n", (unsigned)savedNetworkCount());
#else
  Serial.println("WiFi: fixed network from secrets.h");
#endif

  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {
    pinMode(BUTTONS[i].pin, BUTTONS[i].activeLow ? INPUT_PULLUP : INPUT_PULLDOWN);
    uint64_t bit  = 1ULL << BUTTONS[i].pin;
    bool     held = isPressed(i);
    // A held button counts as "already seen" if it woke us (sent below), was stuck before
    // sleep, or was held at power-on. Any other held button is a NEW press: loop() reports it.
    bool seen = powerOn || (woke & bit) || (stuckMask & bit);
    lastReading[i]  = held;
    stableState[i]  = held && seen;
    lastChangeMs[i] = millis();
  }

  bootCount++;
  Serial.printf("Boot #%lu, woke by: ", (unsigned long)bootCount);
  printWakeReason();
  lastActivityMs = millis();


#if ENABLE_WIFI_SETUP
  // Fresh power-on or reset (never on a button wake, so it can't delay an alert):
  // open the setup page if no network is saved yet, or if the setup button is held.
  if (powerOn) {
    bool openSetup = (savedNetworkCount() == 0) || setupButtonHeld();
#if SETUP_IF_WIFI_FAILS
    if (!openSetup && !connectWiFi(WIFI_TIMEOUT_MS)) {
      Serial.println("WiFi: saved networks unavailable, opening the setup page");
      openSetup = true;
    }
#endif
    if (openSetup) {
      wifiOff();
      beepTimes(3);                                        // 3 blinks: setup mode
      if (runSetupPortal(SETUP_PORTAL_TIMEOUT_S)) beepTimes(2);
      else                                        beep(BEEP_LONG_MS);
      wifiOff();
    }
    lastActivityMs = millis();
  }
#endif

  // Buttons that woke us, as a checkButtons()-style mask (bit i = BUTTONS[i]).
  uint16_t wokeButtons = 0;
  for (uint8_t i = 0; i < NUM_BUTTONS; i++)
    if (woke & (1ULL << BUTTONS[i].pin)) wokeButtons |= (1u << i);

#if ENABLE_WAKE_PAIR
  wokeButtons = handleWakePair(wokeButtons);   // help + overwhelmed held = wake only, no alerts
#endif
#if ENABLE_WIFI_SETUP
  wokeButtons = handleCombo(wokeButtons);      // two buttons held together = WiFi setup, not alerts
#endif

  // Send every button that woke us, in priority order (BUTTONS[] order).
  for (uint8_t i = 0; i < NUM_BUTTONS; i++)
    if (wokeButtons & (1u << i)) handleAlert(BUTTONS[i]);

  if (!woke && (wakeCause == ESP_SLEEP_WAKEUP_EXT0 || wakeCause == ESP_SLEEP_WAKEUP_EXT1))
    Serial.println("Woke by button but could not tell which one");
}

// ---------- Main loop: runs until goToSleep() ----------
void loop() {
  uint16_t presses = checkButtons();                   // all new presses this pass
#if ENABLE_WAKE_PAIR
  presses = handleWakePair(presses);                   // help + overwhelmed held = stay awake, no alerts
#endif
#if ENABLE_WIFI_SETUP
  presses = handleCombo(presses);                      // two buttons held together = WiFi setup
#endif
  for (uint8_t i = 0; i < NUM_BUTTONS; i++)            // priority order
    if (presses & (1u << i)) handleAlert(BUTTONS[i]);

  // Quiet for AWAKE_WINDOW_MS (or awake too long): deep sleep, unless a computer is attached
  // over USB, in which case stay awake so its COM port isn't closed.
  if (millis() - lastActivityMs > AWAKE_WINDOW_MS || millis() > MAX_AWAKE_MS) {
    if (USB_KEEPS_AWAKE && usbHostPresent()) stayAwakeForUsb();
    else                                     goToSleep();
  }
  delay(1);
}