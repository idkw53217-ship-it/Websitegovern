/*
 * Material monitoring prototype - Arduino Uno + HC-SR04
 *
 * ╔══════════════════════════════════════════════════════════════════════════════╗
 * ║ PROJECT TRACE - Arduino Uno Firmware (main.cpp)                            ║
 * ║                                                                              ║
 * ║ ARCHITECTURE:                                                                ║
 * ║   [HC-SR04 Sensor] ──▶ [this firmware] ──▶ USB Serial (115200) ──▶ Python  ║
 * ║                                                                              ║
 * ║ WHAT IS REAL AND WHAT IS SIMULATED                                          ║
 * ║   REAL (measured by HC-SR04):                                               ║
 * ║     - distance_cm (echo time → distance)                                    ║
 * ║     - object present/absent (hysteresis + confirmation sampling)            ║
 * ║     - how long object stayed (present_ms)                                   ║
 * ║     - uptime_ms (millis() since boot)                                       ║
 * ║   SIMULATED (placeholder - ultrasonic CANNOT measure these):                ║
 * ║     - material name (random from catalog)                                   ║
 * ║     - weight_g (random within material range)                               ║
 * ║     - Always flagged "simulated": true in JSON                              ║
 * ║                                                                              ║
 * ║ WIRING:                                                                      ║
 * ║   HC-SR04 VCC → 5V, GND → GND, TRIG → D9, ECHO → D10                       ║
 * ║                                                                              ║
 * ║ OUTPUT FORMAT:                                                               ║
 * ║   One JSON object per line (newline-delimited) at 115200 baud:              ║
 * ║   {"event":"ready","firmware":"material-monitor-proto","version":"0.1.0",...}║
 * ║   {"event":"detection","seq":1,"uptime_ms":2340,"measured":{...},          ║
 * ║    "simulated":{"simulated":true,"material":"Cement Bag","weight_g":24350}} ║
 * ║   {"event":"cleared","seq":1,"uptime_ms":6500,"measured":{"present_ms":4160}}║
 * ║                                                                              ║
 * ║ SENSOR SETTINGS (in this file & sensor_common.h):                           ║
 * ║   DETECT_CM = 25.0      // Object "near" at ≤25cm                           ║
 * ║   RELEASE_CM = 30.0     // Object "gone" at >30cm (hysteresis)              ║
 * ║   CONFIRM_SAMPLES = 3   // Consecutive near readings to confirm             ║
 * ║   CLEAR_SAMPLES = 5     // Consecutive clear readings to confirm exit       ║
 * ║   SAMPLE_INTERVAL_MS = 60 // HC-SR04 needs ≥60ms between pings             ║
 * ║                                                                              ║
 * ║ BUILD & UPLOAD:                                                              ║
 * ║   pio run -e uno -t upload                                                  ║
 * ║   pio device monitor -e uno -b 115200                                       ║
 * ╚══════════════════════════════════════════════════════════════════════════════╝
 *
 * WHAT IS REAL AND WHAT IS SIMULATED
 *   REAL      : distance_cm (HC-SR04 echo time), object present/absent,
 *               how long the object stayed (present_ms), uptime_ms.
 *   SIMULATED : material name and weight_g. An ultrasonic distance sensor
 *               cannot identify materials or measure weight. These values are
 *               randomly generated placeholders and are labelled
 *               "simulated": true in every JSON event.
 *
 * Wiring: HC-SR04 VCC -> 5V, GND -> GND, TRIG -> D9, ECHO -> D10
 *        I2C LCD (16x2 HD44780 + PCF8574) VCC->5V, GND->GND, SDA->A4, SCL->A5
 *        Default I2C address: 0x27 (common) or 0x3F (some modules)
 *
 * Output: one JSON object per line (newline-delimited JSON) at 115200 baud.
 */

#include <Arduino.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---------------------------------------------------------------- Pins ----
constexpr uint8_t PIN_TRIG = 9;
constexpr uint8_t PIN_ECHO = 10;

// I2C LCD settings (SDA=A4, SCL=A5 on Arduino Uno)
constexpr uint8_t LCD_I2C_ADDR = 0x27;  // Change to 0x3F if 0x27 doesn't work
constexpr uint8_t LCD_COLS = 16;
constexpr uint8_t LCD_ROWS = 2;

// LCD instance (I2C)
LiquidCrystal_I2C lcd(LCD_I2C_ADDR, LCD_COLS, LCD_ROWS);

// ------------------------------------------------------------- Settings ---
constexpr unsigned long SERIAL_BAUD = 115200UL;

constexpr float DETECT_CM = 25.0f;   // object counts as "near" at or below this
constexpr float RELEASE_CM = 30.0f;  // object counts as "gone" only above this
                                     // (hysteresis band 25-30 cm stops flicker)

constexpr uint8_t CONFIRM_SAMPLES = 3;  // consecutive near samples to detect
constexpr uint8_t CLEAR_SAMPLES = 5;    // consecutive clear samples to release

constexpr unsigned long SAMPLE_INTERVAL_MS = 60;    // HC-SR04: >= 60 ms between pings
constexpr unsigned long ECHO_TIMEOUT_US = 25000UL;  // ~4.3 m round trip, then give up
constexpr float CM_PER_US = 0.01715f;               // speed of sound / 2, ~20 C

constexpr const char *FIRMWARE_NAME = "material-monitor-proto";
constexpr const char *FIRMWARE_VERSION = "0.1.0";

// ------------------------------------------- Simulated material catalogue --
// Names live in flash (PROGMEM) to save the Uno's 2 KB of SRAM.
static const char MAT_0[] PROGMEM = "Steel Bar";
static const char MAT_1[] PROGMEM = "Aluminum Sheet";
static const char MAT_2[] PROGMEM = "Copper Pipe";
static const char MAT_3[] PROGMEM = "PVC Conduit";
static const char MAT_4[] PROGMEM = "Cement Bag";
static const char MAT_5[] PROGMEM = "Timber Plank";

struct Material {
  const char *name;  // pointer into flash
  uint16_t minG;     // simulated weight range, grams
  uint16_t maxG;
};

static const Material MATERIALS[] PROGMEM = {
    {MAT_0, 8000, 25000}, {MAT_1, 2000, 9000},  {MAT_2, 1500, 7000},
    {MAT_3, 500, 3000},   {MAT_4, 20000, 25000}, {MAT_5, 3000, 15000},
};
constexpr uint8_t MATERIAL_COUNT = sizeof(MATERIALS) / sizeof(MATERIALS[0]);

// ---------------------------------------------------------------- State ---
enum class Zone : uint8_t { Near, Band, Clear };

static bool objectPresent = false;
static uint8_t nearCount = 0;
static uint8_t clearCount = 0;
static unsigned long detectionSeq = 0;
static unsigned long detectedAtMs = 0;
static unsigned long lastSampleMs = 0;

// ------------------------------------------------------------- Sensor -----
// Returns true and sets cm if an echo was received; false on timeout.
static bool measureDistanceCm(float &cm) {
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);

  const unsigned long duration = pulseIn(PIN_ECHO, HIGH, ECHO_TIMEOUT_US);
  if (duration == 0) {
    return false;  // no echo: nothing within range (or sensor problem)
  }
  cm = static_cast<float>(duration) * CM_PER_US;
  return true;
}

static Zone classify(bool hasEcho, float cm) {
  if (!hasEcho) return Zone::Clear;  // nothing reflected back
  if (cm <= DETECT_CM) return Zone::Near;
  if (cm > RELEASE_CM) return Zone::Clear;
  return Zone::Band;
}

// ------------------------------------------------------- JSON output ------
static void emitReady() {
  Serial.print(F("{\"event\":\"ready\",\"firmware\":\""));
  Serial.print(FIRMWARE_NAME);
  Serial.print(F("\",\"version\":\""));
  Serial.print(FIRMWARE_VERSION);
  Serial.print(F("\",\"uptime_ms\":"));
  Serial.print(millis());
  Serial.print(F(",\"config\":{\"detect_cm\":"));
  Serial.print(DETECT_CM, 1);
  Serial.print(F(",\"release_cm\":"));
  Serial.print(RELEASE_CM, 1);
  Serial.print(F(",\"confirm_samples\":"));
  Serial.print(CONFIRM_SAMPLES);
  Serial.print(F(",\"clear_samples\":"));
  Serial.print(CLEAR_SAMPLES);
  Serial.print(F("},\"data_policy\":\"distance is measured; material and "
                 "weight are simulated\"}"));
  Serial.println();
}

static void emitDetection(float cm) {
  const uint8_t idx = static_cast<uint8_t>(random(MATERIAL_COUNT));
  Material m;
  memcpy_P(&m, &MATERIALS[idx], sizeof(Material));
  const long weightG = random(static_cast<long>(m.minG), static_cast<long>(m.maxG) + 1);

  Serial.print(F("{\"event\":\"detection\",\"seq\":"));
  Serial.print(detectionSeq);
  Serial.print(F(",\"uptime_ms\":"));
  Serial.print(millis());

  // --- REAL data from the HC-SR04 ---
  Serial.print(F(",\"measured\":{\"source\":\"hc-sr04\",\"distance_cm\":"));
  Serial.print(cm, 1);
  Serial.print(F(",\"threshold_cm\":"));
  Serial.print(DETECT_CM, 1);
  Serial.print(F("}"));

  // --- SIMULATED placeholder data (NOT measured) ---
  Serial.print(F(",\"simulated\":{\"simulated\":true,\"material\":\""));
  Serial.print(reinterpret_cast<const __FlashStringHelper *>(m.name));
  Serial.print(F("\",\"weight_g\":"));
  Serial.print(weightG);
  Serial.print(F("}}"));
  Serial.println();

  // --- Update LCD ---
  lcd.clear();
  // Line 1: Material name (truncate to 16 chars)
  lcd.print(reinterpret_cast<const __FlashStringHelper *>(m.name));
  // Line 2: Weight and distance
  lcd.setCursor(0, 1);
  lcd.print(weightG / 1000.0, 1);
  lcd.print(F("kg "));
  lcd.print(cm, 1);
  lcd.print(F("cm"));
}

static void emitCleared(unsigned long nowMs) {
  Serial.print(F("{\"event\":\"cleared\",\"seq\":"));
  Serial.print(detectionSeq);
  Serial.print(F(",\"uptime_ms\":"));
  Serial.print(nowMs);
  Serial.print(F(",\"measured\":{\"source\":\"hc-sr04\",\"present_ms\":"));
  Serial.print(nowMs - detectedAtMs);
  Serial.print(F("}}"));
  Serial.println();

  // --- Update LCD ---
  lcd.clear();
  lcd.print(F("Object Left"));
  lcd.setCursor(0, 1);
  unsigned long durationSec = (nowMs - detectedAtMs) / 1000;
  lcd.print(F("Was: "));
  lcd.print(durationSec);
  lcd.print(F("s"));
  delay(2000);  // Show cleared message for 2 seconds
  lcd.clear();
  lcd.print(F("Ready"));
  lcd.setCursor(0, 1);
  lcd.print(F("Monitoring..."));
}

#ifdef DEBUG_STREAM
static void emitDebug(bool hasEcho, float cm, Zone zone) {
  Serial.print(F("{\"event\":\"debug\",\"uptime_ms\":"));
  Serial.print(millis());
  Serial.print(F(",\"distance_cm\":"));
  if (hasEcho) {
    Serial.print(cm, 1);
  } else {
    Serial.print(F("null"));
  }
  Serial.print(F(",\"zone\":\""));
  Serial.print(zone == Zone::Near ? F("near") : (zone == Zone::Band ? F("band") : F("clear")));
  Serial.print(F("\",\"present\":"));
  Serial.print(objectPresent ? F("true") : F("false"));
  Serial.print(F("}"));
  Serial.println();
}
#endif

// ------------------------------------------------------ Arduino entry -----
void setup() {
  Serial.begin(SERIAL_BAUD);
  pinMode(PIN_TRIG, OUTPUT);
  pinMode(PIN_ECHO, INPUT);
  digitalWrite(PIN_TRIG, LOW);

  // Initialize I2C LCD
  Wire.begin();
  lcd.init();
  lcd.backlight();
  lcd.clear();
  lcd.print(F("PROJECT TRACE"));
  lcd.setCursor(0, 1);
  lcd.print(F("Initializing..."));

  // Floating analog pin + timer jitter gives a different random sequence per boot.
  randomSeed(static_cast<unsigned long>(analogRead(A0)) ^ micros());

  delay(100);  // let the sensor settle after power-up
  emitReady();

  // Show ready on LCD
  lcd.clear();
  lcd.print(F("Ready"));
  lcd.setCursor(0, 1);
  lcd.print(F("Monitoring..."));
}

void loop() {
  const unsigned long now = millis();
  if (now - lastSampleMs < SAMPLE_INTERVAL_MS) {
    return;
  }
  lastSampleMs = now;

  float cm = 0.0f;
  const bool hasEcho = measureDistanceCm(cm);
  const Zone zone = classify(hasEcho, cm);

#ifdef DEBUG_STREAM
  emitDebug(hasEcho, cm, zone);
#endif

  if (!objectPresent) {
    // Waiting for an object: need CONFIRM_SAMPLES near readings in a row.
    if (zone == Zone::Near) {
      if (++nearCount >= CONFIRM_SAMPLES) {
        objectPresent = true;
        nearCount = 0;
        clearCount = 0;
        detectionSeq++;
        detectedAtMs = now;
        emitDetection(cm);  // emitted exactly once per presence
      }
    } else {
      nearCount = 0;
    }
  } else {
    // Object already reported: stay silent until it has really gone.
    if (zone == Zone::Clear) {
      if (++clearCount >= CLEAR_SAMPLES) {
        objectPresent = false;
        clearCount = 0;
        nearCount = 0;
        emitCleared(now);
      }
    } else {
      clearCount = 0;  // still near, or inside the 20-25 cm hysteresis band
    }
  }
}
