/**
 * ESP8266 Material Monitor - WiFi-enabled HC-SR04 sensor
 * Sends detection events to backend via HTTP POST
 * 
 * Wiring: HC-SR04 VCC -> 5V (or 3.3V with voltage divider), GND -> GND
 *         TRIG -> GPIO 5 (D1), ECHO -> GPIO 4 (D2) - needs voltage divider!
 * 
 * Configure via platformio.ini build_flags:
 *   -DWIFI_SSID="your_ssid" -DWIFI_PASS="your_pass"
 *   -DBACKEND_HOST="192.168.1.100" -DBACKEND_PORT=8000
 *   -DDEVICE_ID="ESP8266-MAT-01"
 */

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>
#include <ArduinoJson.h>
#include "sensor_common.h"

// ============================ Pin Configuration ============================
#ifndef PIN_TRIG
  #define PIN_TRIG 5   // D1
#endif
#ifndef PIN_ECHO
  #define PIN_ECHO 4   // D2
#endif

// ============================ WiFi/Backend Config ============================
#ifndef WIFI_SSID
  #error "Define WIFI_SSID in platformio.ini build_flags"
#endif
#ifndef WIFI_PASS
  #error "Define WIFI_PASS in platformio.ini build_flags"
#endif
#ifndef BACKEND_HOST
  #error "Define BACKEND_HOST in platformio.ini build_flags"
#endif
#ifndef BACKEND_PORT
  #define BACKEND_PORT 8000
#endif
#ifndef DEVICE_ID
  #define DEVICE_ID "ESP8266-MAT-01"
#endif

const char* WIFI_SSID_STR = WIFI_SSID;
const char* WIFI_PASS_STR = WIFI_PASS;
const char* BACKEND_HOST_STR = BACKEND_HOST;
const uint16_t BACKEND_PORT_NUM = BACKEND_PORT;
const char* DEVICE_ID_STR = DEVICE_ID;
const char* API_ENDPOINT = "/api/sensor-event";

// ============================ Globals ============================
MaterialSensor sensor(PIN_TRIG, PIN_ECHO);
uint32_t last_wifi_check_ = 0;
uint32_t last_heartbeat_ = 0;
uint32_t event_counter_ = 0;
bool wifi_connected_ = false;

// ============================ WiFi Management ============================
void connectWiFi() {
  Serial.printf("[WiFi] Connecting to %s...\n", WIFI_SSID_STR);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID_STR, WIFI_PASS_STR);
  
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  
  if (WiFi.status() == WL_CONNECTED) {
    wifi_connected_ = true;
    Serial.printf("[WiFi] Connected! IP: %s, RSSI: %d dBm\n", 
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
  } else {
    wifi_connected_ = false;
    Serial.println("[WiFi] Connection failed!");
  }
}

void checkWiFi() {
  if (WiFi.status() != WL_CONNECTED) {
    if (wifi_connected_) {
      Serial.println("[WiFi] Disconnected, reconnecting...");
      wifi_connected_ = false;
    }
    connectWiFi();
  } else if (!wifi_connected_) {
    wifi_connected_ = true;
    Serial.printf("[WiFi] Reconnected! IP: %s\n", WiFi.localIP().toString().c_str());
  }
}

// ============================ HTTP Event Sending ============================
bool sendEvent(const DetectionEvent& event) {
  if (!wifi_connected_) return false;

  WiFiClient client;
  HTTPClient http;
  String url = "http://" + String(BACKEND_HOST_STR) + ":" + BACKEND_PORT_NUM + API_ENDPOINT;
  
  http.begin(client, url);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-ID", DEVICE_ID_STR);
  http.setTimeout(5000);

  JsonDocument doc;
  doc["device_id"] = DEVICE_ID_STR;
  doc["event_type"] = event.is_cleared ? "cleared" : "detection";
  doc["seq"] = event.seq;
  doc["uptime_ms"] = event.timestamp_ms;
  doc["free_heap"] = ESP.getFreeHeap();
  doc["rssi"] = WiFi.RSSI();

  JsonObject measured = doc["measured"].to<JsonObject>();
  measured["source"] = "hc-sr04";
  measured["distance_cm"] = round(event.distance_cm * 10) / 10.0;
  measured["threshold_cm"] = DETECT_CM;
  if (event.is_cleared) {
    measured["present_ms"] = event.present_ms;
  }

  JsonObject simulated = doc["simulated"].to<JsonObject>();
  simulated["simulated"] = true;
  if (!event.is_cleared) {
    simulated["material"] = event.material;
    simulated["weight_g"] = round(event.weight_kg * 1000);
  }

  String payload;
  serializeJson(doc, payload);

  int httpCode = http.POST(payload);
  bool success = false;
  
  if (httpCode > 0) {
    if (httpCode == 200 || httpCode == 201 || httpCode == 202) {
      success = true;
      event_counter_++;
      Serial.printf("[HTTP] Event #%lu sent OK (HTTP %d)\n", event.seq, httpCode);
    } else {
      Serial.printf("[HTTP] Error %d: %s\n", httpCode, http.getString().c_str());
    }
  } else {
    Serial.printf("[HTTP] Failed: %s\n", http.errorToString(httpCode).c_str());
  }
  
  http.end();
  return success;
}

// ============================ Heartbeat ============================
void sendHeartbeat() {
  if (!wifi_connected_) return;
  
  WiFiClient client;
  HTTPClient http;
  String url = "http://" + String(BACKEND_HOST_STR) + ":" + BACKEND_PORT_NUM + "/api/heartbeat";
  
  http.begin(client, url);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-ID", DEVICE_ID_STR);
  http.setTimeout(3000);

  JsonDocument doc;
  doc["device_id"] = DEVICE_ID_STR;
  doc["uptime_ms"] = millis();
  doc["free_heap"] = ESP.getFreeHeap();
  doc["rssi"] = WiFi.RSSI();
  doc["events_sent"] = event_counter_;
  doc["firmware"] = "esp8266-material-monitor";
  doc["version"] = "1.0.0";

  String payload;
  serializeJson(doc, payload);
  
  int httpCode = http.POST(payload);
  if (httpCode > 0) {
    Serial.printf("[Heartbeat] OK (HTTP %d)\n", httpCode);
  }
  http.end();
}

// ============================ Arduino Entry Points ============================
void setup() {
  Serial.begin(115200);
  delay(100);
  
  Serial.println("\n=== ESP8266 Material Monitor ===");
  Serial.printf("Device: %s\n", DEVICE_ID_STR);
  Serial.printf("Backend: %s:%d\n", BACKEND_HOST_STR, BACKEND_PORT_NUM);
  
  randomSeed(ESP.getCycleCount() ^ millis());
  
  sensor.begin();
  connectWiFi();
  
  if (wifi_connected_) sendHeartbeat();
  last_heartbeat_ = millis();
}

void loop() {
  if (millis() - last_wifi_check_ > 30000) {
    checkWiFi();
    last_wifi_check_ = millis();
  }

  if (wifi_connected_ && millis() - last_heartbeat_ > 60000) {
    sendHeartbeat();
    last_heartbeat_ = millis();
  }

  DetectionEvent event;
  if (sensor.update(event)) {
    if (event.is_cleared) {
      Serial.printf("[SENSOR] Cleared #%lu | present=%lu ms | dist=%.1f cm\n",
                    event.seq, event.present_ms, event.distance_cm);
    } else {
      Serial.printf("[SENSOR] Detection #%lu | dist=%.1f cm | mat=%s | wt=%.3f kg\n",
                    event.seq, event.distance_cm, event.material, event.weight_kg);
    }
    
    sendEvent(event);
  }
  
  delay(10);
}