/**
 * Shared sensor logic for all platforms (Arduino Uno, ESP32, ESP8266)
 * HC-SR04 ultrasonic distance sensor with hysteresis and confirmation sampling
 */
#ifndef SENSOR_COMMON_H
#define SENSOR_COMMON_H

#include <Arduino.h>

// ============================ Configuration ============================
#ifndef PIN_TRIG
  #define PIN_TRIG 9   // Uno default, overridden in platform-specific files
#endif
#ifndef PIN_ECHO
  #define PIN_ECHO 10
#endif

#ifndef DETECT_CM
  #define DETECT_CM 20.0f      // Object "near" threshold
#endif
#ifndef RELEASE_CM
  #define RELEASE_CM 25.0f     // Object "gone" threshold (hysteresis)
#endif
#ifndef CONFIRM_SAMPLES
  #define CONFIRM_SAMPLES 3    // Consecutive near readings to confirm
#endif
#ifndef CLEAR_SAMPLES
  #define CLEAR_SAMPLES 5      // Consecutive clear readings to release
#endif
#ifndef SAMPLE_INTERVAL_MS
  #define SAMPLE_INTERVAL_MS 60
#endif
#ifndef ECHO_TIMEOUT_US
  #define ECHO_TIMEOUT_US 25000UL
#endif
#ifndef CM_PER_US
  #define CM_PER_US 0.01715f
#endif

// ============================ Types ============================
enum class Zone : uint8_t { Near, Band, Clear };

struct DetectionEvent {
  uint32_t seq;           // Event sequence number
  float distance_cm;      // Measured distance
  uint32_t timestamp_ms;  // Device uptime when detected
  bool simulated;         // Always true for material/weight (ultrasonic can't measure these)
  const char* material;   // Simulated material name
  float weight_kg;        // Simulated weight in kg
  uint32_t present_ms;    // Duration object stayed (for cleared event)
  bool is_cleared;        // True for "object left" event
};

// ============================ Sensor Class ============================
class MaterialSensor {
public:
  MaterialSensor(uint8_t trig_pin, uint8_t echo_pin)
    : trig_pin_(trig_pin), echo_pin_(echo_pin) {}

  void begin() {
    pinMode(trig_pin_, OUTPUT);
    pinMode(echo_pin_, INPUT);
    digitalWrite(trig_pin_, LOW);
    last_sample_ms_ = 0;
    near_count_ = 0;
    clear_count_ = 0;
    detection_seq_ = 0;
    detected_at_ms_ = 0;
    object_present_ = false;
  }

  // Call this in loop(). Returns true if an event was generated (fills event struct)
  bool update(DetectionEvent& event) {
    uint32_t now = millis();
    if (now - last_sample_ms_ < SAMPLE_INTERVAL_MS) return false;
    last_sample_ms_ = now;

    float cm = 0;
    bool has_echo = measureDistance(cm);
    Zone zone = classify(has_echo, cm);

    if (!object_present_) {
      if (zone == Zone::Near) {
        if (++near_count_ >= CONFIRM_SAMPLES) {
          object_present_ = true;
          near_count_ = 0;
          clear_count_ = 0;
          detection_seq_++;
          detected_at_ms_ = now;
          fillDetectionEvent(event, cm, now, false);
          return true;  // Detection event
        }
      } else {
        near_count_ = 0;
      }
    } else {
      if (zone == Zone::Clear) {
        if (++clear_count_ >= CLEAR_SAMPLES) {
          object_present_ = false;
          clear_count_ = 0;
          near_count_ = 0;
          fillDetectionEvent(event, cm, now, true);
          return true;  // Cleared event
        }
      } else {
        clear_count_ = 0;
      }
    }
    return false;
  }

  bool isObjectPresent() const { return object_present_; }
  uint32_t getDetectionSeq() const { return detection_seq_; }

private:
  const uint8_t trig_pin_;
  const uint8_t echo_pin_;

  uint32_t last_sample_ms_;
  uint8_t near_count_;
  uint8_t clear_count_;
  uint32_t detection_seq_;
  uint32_t detected_at_ms_;
  bool object_present_;

  // Simulated material catalog (same as Uno firmware)
  struct Material { const char* name; uint16_t min_g; uint16_t max_g; };
  static const Material materials_[6];
  static constexpr uint8_t MATERIAL_COUNT = 6;

  bool measureDistance(float& cm) {
    digitalWrite(trig_pin_, LOW);
    delayMicroseconds(2);
    digitalWrite(trig_pin_, HIGH);
    delayMicroseconds(10);
    digitalWrite(trig_pin_, LOW);

    uint32_t duration = pulseIn(echo_pin_, HIGH, ECHO_TIMEOUT_US);
    if (duration == 0) return false;
    cm = duration * CM_PER_US;
    return true;
  }

  Zone classify(bool has_echo, float cm) {
    if (!has_echo) return Zone::Clear;
    if (cm <= DETECT_CM) return Zone::Near;
    if (cm > RELEASE_CM) return Zone::Clear;
    return Zone::Band;
  }

  void fillDetectionEvent(DetectionEvent& ev, float cm, uint32_t now, bool cleared) {
    ev.seq = detection_seq_;
    ev.distance_cm = cm;
    ev.timestamp_ms = now;
    ev.simulated = true;
    ev.is_cleared = cleared;

    if (!cleared) {
      // Pick a random material for simulation
      uint8_t idx = random(MATERIAL_COUNT);
      const Material& m = materials_[idx];
      ev.material = m.name;
      ev.weight_kg = random(m.min_g, m.max_g + 1) / 1000.0f;
      ev.present_ms = 0;
    } else {
      ev.material = "";
      ev.weight_kg = 0;
      ev.present_ms = now - detected_at_ms_;
    }
  }
};

// Material catalog (in flash where possible)
const MaterialSensor::Material MaterialSensor::materials_[6] = {
  {"Steel Bar", 8000, 25000},
  {"Aluminum Sheet", 2000, 9000},
  {"Copper Pipe", 1500, 7000},
  {"PVC Conduit", 500, 3000},
  {"Cement Bag", 20000, 25000},
  {"Timber Plank", 3000, 15000}
};

#endif // SENSOR_COMMON_H