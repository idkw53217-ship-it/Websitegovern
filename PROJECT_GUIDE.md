# PROJECT TRACE - Construction Monitoring Platform
## Complete Architecture Guide for AI/Developers

---

## 🎯 PROJECT OVERVIEW

**Purpose**: Real-time material monitoring for construction sites using ultrasonic sensors (HC-SR04) connected via Arduino Uno (USB Serial) or ESP32/ESP8266 (WiFi).

**Key Principle**: 
- **REAL (Measured)**: Distance from HC-SR04, object presence/absence, duration
- **SIMULATED (Placeholder)**: Material name, weight - ultrasonic sensors CANNOT identify materials or measure weight

---

## 🏗️ SYSTEM ARCHITECTURE

```
┌─────────────────┐     USB Serial      ┌──────────────────┐     WebSocket      ┌─────────────┐
│  Arduino Uno    │ ──────────────────▶ │  Python Bridge   │ ◀───────────────── │  Web UI     │
│  + HC-SR04      │   115200 baud       │  serial_reader.py│   ws://localhost:8765│  index.html │
└─────────────────┘                     │  (port 8765)     │                    └─────────────┘
                                        └────────┬─────────┘
                                                 │ HTTP API
                                                 │ :8000
                                        ┌────────▼─────────┐
                                        │   ESP32/ESP8266  │
                                        │   (WiFi)         │
                                        └──────────────────┘
```

---

## 📁 FILE STRUCTURE & RESPONSIBILITIES

### **C++ Firmware** (`src/`)
| File | Platform | Purpose |
|------|----------|---------|
| `main.cpp` | Arduino Uno | Reads HC-SR04, outputs JSON lines via Serial |
| `esp32_main.cpp` | ESP32 | Same sensor logic + WiFi + HTTP POST to backend |
| `esp8266_main.cpp` | ESP8266 | Same as ESP32 but for ESP8266 |
| `sensor_common.h` | All | Shared sensor logic (hysteresis, confirmation sampling) |

**Build Config**: `platformio.ini` - Three environments: `uno`, `esp32`, `esp8266`

### **Python Backend** (`serial_reader.py`)
**Single script doing 3 jobs:**
1. **Serial Listener** - Reads Arduino JSON from USB (COM port)
2. **HTTP Server** (port 8000) - Receives POST from ESP32/ESP8266
3. **WebSocket Server** (port 8765) - Broadcasts events to web UI
4. **CSV Logger** - Persists all events to `logs/material_records.csv`

### **Web Frontend** 
| File | Purpose |
|------|---------|
| `index.html` | Single-page app with Dashboard, Sensors, Materials, Settings pages |
| `app.js` | All UI logic: WebSocket client, rendering, state management |

---

## 🔄 DATA FLOW DETAILS

### **1. Arduino Uno → Python (Serial)**
```
Arduino sends (one JSON per line, newline-delimited):
{"event":"ready","firmware":"material-monitor-proto","version":"0.1.0","uptime_ms":120,...}
{"event":"detection","seq":1,"uptime_ms":2340,"measured":{"source":"hc-sr04","distance_cm":12.5,"threshold_cm":20.0},"simulated":{"simulated":true,"material":"Cement Bag","weight_g":24350}}
{"event":"cleared","seq":1,"uptime_ms":6500,"measured":{"source":"hc-sr04","present_ms":4160}}
```

Python `Reader.handle_line()` parses → validates → logs CSV → broadcasts WebSocket

### **2. ESP32/ESP8266 → Python (HTTP)**
```
POST http://BACKEND_HOST:8000/api/sensor-event
Headers: X-Device-ID: ESP32-MAT-01, Content-Type: application/json
Body: {
  "device_id":"ESP32-MAT-01",
  "event_type":"detection",
  "seq":1,
  "uptime_ms":2340,
  "measured":{"distance_cm":12.5,"threshold_cm":20.0},
  "simulated":{"material":"Cement Bag","weight_g":24350},
  "free_heap":123456,
  "rssi":-45
}
```

Python `HttpServer.handle_sensor_event()` converts to firmware format → `Reader.handle_line()`

### **3. Python → Web UI (WebSocket)**
```
ws://localhost:8765

Messages from Python:
{ "type":"ready", "firmware":"...", "version":"...", "timestamp":"...", "device_id":"UNO-01", "device_type":"arduino" }
{ "type":"event", "event_type":"OBJECT_DETECTED", "event_id":1, "timestamp":"...", "device_id":"UNO-01", "device_type":"arduino", "material":"Cement Bag", "weight_kg":24.35, "distance_cm":12.5, "simulated":true }
{ "type":"event", "event_type":"OBJECT_LEFT", "event_id":1, "timestamp":"...", "device_id":"UNO-01", "device_type":"arduino", "present_ms":4160 }
```

Web UI `handleWSMessage()` receives → updates `S.liveRecs` + `S.events` → re-renders

---

## 🎛️ KEY CONFIGURATION POINTS

### **Ports (MUST MATCH)**
| Component | Port | Config Location |
|-----------|------|-----------------|
| WebSocket | 8765 | `app.js:WS_URL`, `serial_reader.py:WS_PORT` |
| HTTP API | 8000 | `app.js:HTTP_API`, `serial_reader.py:HTTP_PORT`, `platformio.ini:BACKEND_PORT` |
| Serial Baud | 115200 | `main.cpp:SERIAL_BAUD`, `serial_reader.py:DEFAULT_BAUD` |

### **Sensor Thresholds** (in `sensor_common.h` / `main.cpp`)
```cpp
DETECT_CM = 20.0    // Object "near" at ≤20cm
RELEASE_CM = 25.0   // Object "gone" at >25cm (hysteresis prevents flicker)
CONFIRM_SAMPLES = 3 // Consecutive near readings to confirm detection
CLEAR_SAMPLES = 5   // Consecutive clear readings to confirm exit
SAMPLE_INTERVAL_MS = 60 // HC-SR04 needs ≥60ms between pings
```

### **ESP32/ESP8266 WiFi Config** (in `platformio.ini`)
```ini
build_flags = 
  -DWIFI_SSID="your_wifi"
  -DWIFI_PASS="your_password"
  -DBACKEND_HOST="192.168.1.xxx"  # YOUR LAPTOP LAN IP (not localhost!)
  -DBACKEND_PORT=8000
  -DDEVICE_ID="ESP32-MAT-01"
```

---

## 🚀 HOW TO RUN (STEP BY STEP)

### **Option A: Arduino Uno Only (Serial)**
```bash
# 1. Flash firmware
pio run -e uno -t upload

# 2. Find serial port
python serial_reader.py --list-ports
# → Note your port (e.g., COM5)

# 3. Start Python backend
python serial_reader.py --port COM5 --ws-port 8765 --http-port 8000 --device-id "UNO-01" --device-type arduino

# 4. Start web server (separate terminal)
python -m http.server 5500

# 5. Open browser
# http://localhost:5500/index.html
```

### **Option B: ESP32/ESP8266 (WiFi)**
```bash
# 1. Edit platformio.ini with your WiFi + laptop LAN IP
# 2. Flash
pio run -e esp32 -t upload

# 3. Start Python backend (no --port needed)
python serial_reader.py --ws-port 8765 --http-port 8000

# 4. Start web server
python -m http.server 5500

# 5. Open browser
```

### **Option C: Simulation (No Hardware)**
```bash
python serial_reader.py --simulate --ws-port 8765 --http-port 8000
# + web server on 5500
```

---

## 🔧 COMMON ISSUES & FIXES

| Symptom | Cause | Fix |
|---------|-------|-----|
| "Cannot open COM5: Access denied" | Arduino IDE Serial Monitor open | Close all other terminal programs |
| Web UI shows "Disconnected" | WebSocket not running | Check Python terminal for "WebSocket server started on ws://0.0.0.0:8765" |
| ESP32 can't connect | Wrong BACKEND_HOST | Use laptop's **LAN IP** (192.168.x.x), not localhost |
| No detection events | Sensor wiring / threshold | Check TRIG→D9, ECHO→D10, VCC→5V; object within 20cm |
| "Port 8765 already in use" | Old process running | `taskkill /f /im python.exe` then restart |

---

## 📊 DATA MODELS

### **Python `Reader` Event Types**
```python
# After validation, events have:
{
  "type": "OBJECT_DETECTED" | "OBJECT_LEFT",
  "event_id": 1,
  "material": "Cement Bag",      # Only for detections
  "weight_kg": 24.35,            # Only for detections
  "distance_cm": 12.5,           # Only for detections (REAL)
  "simulated": true,             # Always true for material/weight
  "present_ms": 4160             # Only for cleared (REAL)
}
```

### **JavaScript State (`S` in app.js)**
```javascript
S = {
  project: {...},           // Project metadata
  cam: {...},               // Camera config
  ui: {compact: false},     // UI preferences
  sensors: {                // Device registry (from heartbeats)
    "UNO-01": {online: true, ip: "...", events_sent: 5, rssi: -45, ...}
  },
  events: [],               // All historical events (max 500)
  liveRecs: [],             // Current live feed (for UI)
  approved: [...],          // BOQ materials
  obs: [...],               // CCTV observations
  timeline: [...]           // Timeline events
}
```

---

## 🎨 UI PAGES & FEATURES

| Page | Key Features |
|------|--------------|
| **Dashboard** | Stats cards, live feed, recent detections table, quick actions |
| **Sensors** | Device grid (online/offline), live event log, connect/disconnect WS |
| **Materials** | BOQ vs Sensor vs CCTV comparison, verification required table |
| **Settings** | Project info, camera config, compact mode, export CSV |

**Clear Feed Button** (Dashboard & Sensors): 5-second countdown confirmation, clears only UI (not CSV)

---

## 🔑 KEY CODE ENTRY POINTS

### **Python** (`serial_reader.py`)
- `main()` → `main_async()` - Entry point, argument parsing
- `Reader.handle_line()` - Core pipeline: parse → validate → log → broadcast
- `HttpServer.handle_sensor_event()` - ESP32/8266 HTTP endpoint
- `ws_manager.broadcast()` - WebSocket broadcast to all clients

### **JavaScript** (`app.js`)
- `init()` - DOMContentLoaded, loads state, starts WS connection
- `connectWS()` / `disconnectWS()` - WebSocket lifecycle
- `handleWSMessage()` - Routes ready/event/device_list/heartbeat
- `renderDashboard()` / `renderSensors()` / `renderMaterials()` - Page renderers
- `confirmClearFeed()` / `executeClearFeed()` - 5s countdown clear

### **C++** (`src/main.cpp`)
- `setup()` - Serial begin, pin modes, random seed, emit ready
- `loop()` - Timed sampling (60ms), measure → classify → state machine → emit
- `emitDetection()` / `emitCleared()` - JSON output formatting

---

## 🧪 TESTING CHECKLIST

- [ ] Arduino flashes and outputs "ready" JSON at 115200 baud
- [ ] Wave hand → detection event with distance_cm ≤ 20
- [ ] Remove hand → cleared event with present_ms
- [ ] Python receives serial, logs CSV, broadcasts WS
- [ ] Web UI shows "Live" (green), device appears in sidebar
- [ ] Live feed shows detection with material (simulated) + distance (real)
- [ ] Recent detections table updates
- [ ] Clear Feed button works with 5s countdown
- [ ] CSV file written to `logs/material_records.csv`
- [ ] ESP32/8266 (if used) connects to WiFi, posts to HTTP API
- [ ] Device appears in Sensors page with RSSI/heap info

---

## 📝 EXTENDING THE SYSTEM

### **Add New Sensor Type**
1. Add to `sensor_common.h` Material catalog
2. Update `main.cpp` / `esp32_main.cpp` pin config if needed
3. Ensure JSON format matches (event, seq, uptime_ms, measured, simulated)

### **Add New Web Page**
1. Add HTML section in `index.html` with `id="page-xxx"` and `hidden`
2. Add entry to `PAGES` object in `app.js`
3. Add case in `renderPage()` switch
4. Add nav button in `renderNav()`

### **Add Database Persistence**
- Replace CSV logger in `serial_reader.py` with SQLite/PostgreSQL
- Add REST API endpoints in `HttpServer` for historical queries

---

## 📞 QUICK DEBUG COMMANDS

```bash
# Test serial port
python serial_reader.py --list-ports
python serial_reader.py --port COM5 --baud 115200

# Test HTTP API
curl http://localhost:8000/api/health
curl http://localhost:8000/api/devices

# Test WebSocket (install websocat)
websocat ws://localhost:8765

# View CSV
type logs\material_records.csv

# Monitor Arduino serial (PlatformIO)
pio device monitor -e uno -b 115200
```

---

*Last Updated: 2026-11-21*
*Project: PROJECT TRACE - Construction Monitoring Platform*