#!/usr/bin/env python3
"""
serial_reader.py - listens to the Arduino material monitor over USB serial.

╔═══════════════════════════════════════════════════════════════════════════════╗
║ PROJECT TRACE - Python Bridge                                                ║
║                                                                              ║
║ ARCHITECTURE:                                                                ║
║   Arduino Uno (USB Serial) ──▶ [this script] ──▶ WebSocket (port 8765) ──▶  ║
║   ESP32/ESP8266 (WiFi HTTP) ──▶ [this script:8000] ──▶ Web UI (index.html)  ║
║                                                                              ║
║ THREE ROLES IN ONE SCRIPT:                                                   ║
║   1. SERIAL LISTENER - Reads Arduino JSON from COM port (115200 baud)       ║
║   2. HTTP SERVER     - Receives POST from ESP32/ESP8266 on port 8000        ║
║   3. WEBSOCKET SERVER- Broadcasts events to web UI on port 8765             ║
║   4. CSV LOGGER      - Persists all events to logs/material_records.csv     ║
║                                                                              ║
║ DATA FLOW:                                                                   ║
║   Serial/HTTP → Reader.handle_line() → validate → CSV + WebSocket broadcast ║
║                                                                              ║
║ KEY ENTRY POINTS:                                                            ║
║   - main() → main_async() - Entry point, arg parsing                        ║
║   - Reader.handle_line()  - Core pipeline: parse → validate → log → broadcast║
║   - HttpServer.handle_sensor_event() - ESP32/8266 HTTP endpoint             ║
║   - ws_manager.broadcast() - WebSocket broadcast to all clients             ║
║                                                                              ║
║ RUN COMMANDS:                                                                ║
║   python serial_reader.py --port COM5 --ws-port 8765 --http-port 8000       ║
║   python serial_reader.py --simulate --ws-port 8765 --http-port 8000        ║
║   python serial_reader.py --list-ports                                      ║
╚═══════════════════════════════════════════════════════════════════════════════╝

What it does
    1. Opens the Arduino's USB serial port (PySerial).
    2. Reads one JSON message per line, as sent by src/main.cpp.
    3. Validates each message, stamps it with the laptop's clock,
       prints it in the terminal and appends it to a CSV file.
    4. Broadcasts live events via WebSocket to connected web clients.

REAL vs SIMULATED data (this matches the firmware)
    REAL      : distance_cm (from the HC-SR04) and how long the object stayed.
    SIMULATED : material and weight. The Arduino makes these up; they are always
                flagged "simulated": true and this program never treats them as
                real measurements.

Quick start
    pip install pyserial websockets aiohttp
    python serial_reader.py --list-ports
    python serial_reader.py --port COM3
    python serial_reader.py --simulate        (no Arduino needed)
"""

import argparse
import asyncio
import csv
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path

# PySerial is imported carefully so --simulate still works without it.
try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

# WebSocket support
try:
    import websockets
    WEBSOCKETS_AVAILABLE = True
except ImportError:
    WEBSOCKETS_AVAILABLE = False
    websockets = None

# HTTP server support (aiohttp) for ESP32/ESP8266 devices
try:
    from aiohttp import web
    AIOHTTP_AVAILABLE = True
except ImportError:
    AIOHTTP_AVAILABLE = False
    web = None

# Default ports
WS_PORT = 8765
HTTP_PORT = 8000


# ============================================================ Settings =====

# Must match SERIAL_BAUD in the firmware (src/main.cpp). Override with --baud.
DEFAULT_BAUD = 115200


# ============================================================ WebSocket Manager =====

class WebSocketManager:
    """Manages WebSocket connections and broadcasts events to all connected clients."""
    
    def __init__(self):
        self.clients = set()
        self.server = None
    
    async def register(self, websocket):
        """Register a new WebSocket client."""
        self.clients.add(websocket)
        print(f"[WS   ] Client connected. Total clients: {len(self.clients)}")
        try:
            await websocket.wait_closed()
        finally:
            self.clients.remove(websocket)
            print(f"[WS   ] Client disconnected. Total clients: {len(self.clients)}")
    
    async def broadcast(self, message: dict):
        """Broadcast a JSON message to all connected clients."""
        if not self.clients:
            return
        data = json.dumps(message, separators=(",", ":"))
        # Send to all clients, removing any that fail
        disconnected = set()
        for client in self.clients:
            try:
                await client.send(data)
            except Exception:
                disconnected.add(client)
        for client in disconnected:
            self.clients.discard(client)
    
    async def start_server(self, host="0.0.0.0", port=WS_PORT):
        """Start the WebSocket server."""
        if not WEBSOCKETS_AVAILABLE:
            print("[WS   ] WebSocket server not available (install 'websockets' package)")
            return None
        self.server = await websockets.serve(self.register, host, port)
        print(f"[WS   ] WebSocket server started on ws://{host}:{port}")
        return self.server


# Global WebSocket manager instance
ws_manager = WebSocketManager()

# Global HTTP server instance (created in main_async)
http_server = None

# ============================================================ HTTP Server for ESP Devices =====

class HttpServer:
    """HTTP server to receive sensor events from ESP32/ESP8266 devices via POST."""
    
    def __init__(self, reader, ws_manager, host="0.0.0.0", port=HTTP_PORT):
        self.reader = reader
        self.ws_manager = ws_manager
        self.host = host
        self.port = port
        self.app = None
        self.runner = None
        self.site = None
        self.devices = {}
    
    def setup_routes(self):
        self.app = web.Application()
        self.app.router.add_post("/api/sensor-event", self.handle_sensor_event)
        self.app.router.add_post("/api/heartbeat", self.handle_heartbeat)
        self.app.router.add_get("/api/devices", self.handle_list_devices)
        self.app.router.add_get("/api/health", self.handle_health)
        self.app.middlewares.append(self.cors_middleware)
    
    @web.middleware
    async def cors_middleware(self, request, handler):
        if request.method == "OPTIONS":
            return web.Response()
        response = await handler(request)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Device-ID"
        return response
    
    async def handle_sensor_event(self, request):
        device_id = request.headers.get("X-Device-ID", "unknown")
        try:
            data = await request.json()
        except Exception as e:
            return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)
        
        required = ["device_id", "event_type", "seq", "uptime_ms", "measured"]
        for field in required:
            if field not in data:
                return web.json_response({"error": f"Missing field: {field}"}, status=400)
        
        if data["device_id"] != device_id:
            return web.json_response({"error": "Device ID mismatch"}, status=400)
        
        self.devices[device_id] = {
            "last_seen": datetime.now().astimezone().isoformat(timespec="seconds"),
            "ip": request.remote,
            "events_sent": self.devices.get(device_id, {}).get("events_sent", 0) + 1,
            "rssi": data.get("rssi"),
            "free_heap": data.get("free_heap"),
        }
        
        firmware_msg = self._convert_to_firmware_format(data)
        if firmware_msg:
            received_at = now_timestamp()
            message, error = parse_json(json.dumps(firmware_msg))
            if not error:
                result, error = validate_message(message)
                if not error:
                    try:
                        # Determine device type from device_id
                        device_type = "esp32" if "esp32" in device_id.lower() else "esp8266" if "esp8266" in device_id.lower() else "esp"
                        self.reader.handle_line(json.dumps(firmware_msg), received_at, device_id, device_type)
                        return web.json_response({"status": "ok", "event_id": data["seq"]})
                    except Exception as e:
                        print(f"[HTTP ] Error in reader.handle_line: {e}")
                        return web.json_response({"error": f"Processing error: {e}"}, status=500)
        
        return web.json_response({"error": "Invalid event format"}, status=400)

    async def handle_heartbeat(self, request):
        device_id = request.headers.get("X-Device-ID", "unknown")
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)
        
        self.devices[device_id] = {
            "last_seen": datetime.now().astimezone().isoformat(timespec="seconds"),
            "ip": request.remote,
            "events_sent": self.devices.get(device_id, {}).get("events_sent", 0),
            "rssi": data.get("rssi"),
            "free_heap": data.get("free_heap"),
            "uptime_ms": data.get("uptime_ms"),
            "firmware": data.get("firmware"),
            "version": data.get("version"),
        }
        
        print(f"[HTTP ] Heartbeat from {device_id} (RSSI: {data.get('rssi')} dBm, Heap: {data.get('free_heap')} bytes)")
        return web.json_response({"status": "ok"})
    
    async def handle_list_devices(self, request):
        return web.json_response({"devices": self.devices})
    
    async def handle_health(self, request):
        return web.json_response({
            "status": "ok",
            "websocket_clients": len(self.ws_manager.clients),
            "registered_devices": len(self.devices),
            "uptime_seconds": int(time.time())
        })
    
    def _convert_to_firmware_format(self, data):
        event_type = data["event_type"]
        seq = data["seq"]
        uptime_ms = data["uptime_ms"]
        measured = data["measured"]
        simulated = data.get("simulated", {})
        
        if event_type == "detection":
            return {
                "event": "detection",
                "seq": seq,
                "uptime_ms": uptime_ms,
                "measured": {
                    "source": "hc-sr04",
                    "distance_cm": measured.get("distance_cm"),
                    "threshold_cm": measured.get("threshold_cm", 20.0)
                },
                "simulated": {
                    "simulated": True,
                    "material": simulated.get("material", "Unknown"),
                    "weight_g": simulated.get("weight_g", 0)
                }
            }
        else:
            return {
                "event": "cleared",
                "seq": seq,
                "uptime_ms": uptime_ms,
                "measured": {
                    "source": "hc-sr04",
                    "present_ms": measured.get("present_ms", 0)
                }
            }
    
    async def start(self):
        if not AIOHTTP_AVAILABLE:
            print("[HTTP ] aiohttp not installed. Install with: pip install aiohttp")
            return False
        self.setup_routes()
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, self.host, self.port)
        await self.site.start()
        print(f"[HTTP ] Server started on http://{self.host}:{self.port}")
        return True
    
    async def stop(self):
        if self.site:
            await self.site.stop()
        if self.runner:
            await self.runner.cleanup()
        print("[HTTP ] Server stopped")

# Paths are relative to THIS file, so the program works from any folder.
SCRIPT_DIR = Path(__file__).resolve().parent
LOG_DIR = SCRIPT_DIR / "logs"
CSV_PATH = LOG_DIR / "material_records.csv"       # your real records
TEST_CSV_PATH = LOG_DIR / "test_records.csv"      # used only by --simulate

CSV_COLUMNS = [
    "Event ID",
    "Event Type",
    "Material",
    "Weight (kg)",
    "Distance (cm)",
    "Timestamp",
    "Simulated",
]

# The firmware's event names -> the names this program uses.
FIRMWARE_EVENT_NAMES = {
    "detection": "OBJECT_DETECTED",
    "cleared": "OBJECT_LEFT",
}

MAX_DISTANCE_CM = 400.0      # HC-SR04 limit; larger values are not credible
RECONNECT_DELAY_S = 3        # wait between reconnect attempts
MAX_LINE_BYTES = 1024        # a real message is ~250 bytes; more means garbage
BAUD_HINT_AFTER = 5          # bad lines in a row (with no good one yet) -> hint
SIM_DELAY_S = 0.6            # pause between lines in --simulate mode


# ======================================================== Small helpers ====

def now_timestamp():
    """Laptop time with timezone offset, to the millisecond (ISO 8601)."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def is_number(value):
    """True for a real, finite number. (bool is excluded: True is not a number here.)"""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def is_whole_number(value):
    return isinstance(value, int) and not isinstance(value, bool)


def blank_if_none(value):
    """CSV cells for data the Arduino did not send stay EMPTY - never invented."""
    return "" if value is None else value


# ================================================ Parsing and validation ===

def parse_json(text):
    """Turn one line of text into a dict. Returns (dict, None) or (None, error)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        return None, f"invalid JSON ({err.msg} at character {err.pos})"
    if not isinstance(data, dict):
        return None, "JSON is valid but is not an object { ... }"
    return data, None


def validate_message(msg):
    """
    Check a parsed message against the firmware's format.
    Returns (result, None) if OK, or (None, error_text) if not.
    result["type"] is one of: READY, DEBUG, OBJECT_DETECTED, OBJECT_LEFT.
    """
    name = msg.get("event")
    if not isinstance(name, str):
        return None, "missing or non-text 'event' field"

    # Messages that are not detections ------------------------------------
    if name == "ready":
        return {"type": "READY",
                "firmware": msg.get("firmware"),
                "version": msg.get("version")}, None
    if name == "debug":
        return {"type": "DEBUG", "raw": msg}, None
    if name not in FIRMWARE_EVENT_NAMES:
        return None, (f"unknown event name {name!r} "
                      "(this firmware sends 'ready', 'detection' and 'cleared')")

    # Detection / cleared: both need a valid event number ------------------
    event_id = msg.get("seq")
    if not is_whole_number(event_id) or event_id < 0:
        return None, "'seq' (event ID) must be a whole number"

    result = {
        "type": FIRMWARE_EVENT_NAMES[name],
        "event_id": event_id,
        "material": None,       # stay None unless the Arduino really sent them
        "weight_kg": None,
        "distance_cm": None,
        "simulated": None,
        "present_ms": None,
    }

    if name == "detection":
        measured = msg.get("measured")
        if not isinstance(measured, dict):
            return None, "detection has no 'measured' object"
        distance = measured.get("distance_cm")
        if not is_number(distance) or not (0 < distance <= MAX_DISTANCE_CM):
            return None, (f"'measured.distance_cm' must be a number between 0 and "
                          f"{MAX_DISTANCE_CM:g}, got {distance!r}")

        simulated = msg.get("simulated")
        if not isinstance(simulated, dict):
            return None, "detection has no 'simulated' object"
        material = simulated.get("material")
        weight_g = simulated.get("weight_g")
        flag = simulated.get("simulated")
        if not isinstance(material, str) or not material.strip():
            return None, "'simulated.material' must be non-empty text"
        if not is_number(weight_g) or weight_g < 0:
            return None, f"'simulated.weight_g' must be a number >= 0, got {weight_g!r}"
        if not isinstance(flag, bool):
            return None, "'simulated.simulated' must be true or false"

        result["distance_cm"] = float(distance)
        result["material"] = material.strip()
        # Unit change only (grams -> kilograms). The value is still SIMULATED.
        result["weight_kg"] = weight_g / 1000.0
        result["simulated"] = flag

    else:  # cleared
        measured = msg.get("measured", {})
        if not isinstance(measured, dict):
            return None, "'measured' must be an object"
        present_ms = measured.get("present_ms")
        if present_ms is not None:
            if not is_number(present_ms) or present_ms < 0:
                return None, f"'measured.present_ms' must be a number >= 0, got {present_ms!r}"
        result["present_ms"] = present_ms

    return result, None


# ============================================================ CSV file =====

class CsvLogger:
    """
    Appends rows to a CSV file.
    - Creates the folder and header if needed; never overwrites old records.
    - If the file can't be written (for example it is open in Excel), rows wait
      in memory and are retried, so nothing is lost.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.pending = []          # rows not yet written to disk
        self._warned = False
        self._prepare_file()

    def _prepare_file(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)

        if not self.path.exists() or self.path.stat().st_size == 0:
            with open(self.path, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(CSV_COLUMNS)
            return

        # File already exists: keep it, but make sure it has our column layout.
        # ("utf-8-sig" tolerates the invisible marker Excel may add.)
        with open(self.path, "r", newline="", encoding="utf-8-sig") as f:
            first_row = next(csv.reader(f), [])
        if first_row != CSV_COLUMNS:
            raise ValueError(
                f"{self.path} already exists but its header is different from "
                f"the expected columns.\n  Found   : {first_row}\n"
                f"  Expected: {CSV_COLUMNS}\n"
                "  Rename or move that file, then run again. (Nothing was changed.)")

    def save(self, row):
        """Queue one row and try to write it. Returns True if it reached the disk."""
        self.pending.append(row)
        return self.flush_pending()

    def flush_pending(self):
        """Write any waiting rows. Safe to call often."""
        if not self.pending:
            return True
        try:
            with open(self.path, "a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows(self.pending)
        except OSError as err:
            if not self._warned:
                print(f"[ERROR] Cannot write to {self.path}: {err}")
                print("        Is the CSV open in Excel? Close it. "
                      f"{len(self.pending)} record(s) are held in memory and will be retried.")
                self._warned = True
            return False
        if self._warned:
            print(f"[INFO ] CSV is writable again - saved {len(self.pending)} waiting record(s).")
            self._warned = False
        self.pending.clear()
        return True


def build_csv_row(ev, received_at):
    """Turn a validated event into one CSV row (same order as CSV_COLUMNS)."""
    return [
        ev["event_id"],
        ev["type"],
        blank_if_none(ev["material"]),
        blank_if_none(ev["weight_kg"]),
        blank_if_none(ev["distance_cm"]),
        received_at,
        "" if ev["simulated"] is None else str(ev["simulated"]).lower(),
    ]


# ===================================================== Terminal display ====

def print_event(ev, received_at, saved):
    """Show one detection / exit event in a readable way."""
    print()
    if ev["type"] == "OBJECT_DETECTED":
        tag = "SIMULATED" if ev["simulated"] else "not flagged as simulated"
        print(f"[{received_at}] OBJECT DETECTED  (event #{ev['event_id']})")
        print(f"    Material : {ev['material']:<18} [{tag}]")
        print(f"    Weight   : {ev['weight_kg']:.3f} kg".ljust(33) + f" [{tag}]")
        print(f"    Distance : {ev['distance_cm']:.1f} cm".ljust(33) + " [MEASURED by HC-SR04]")
    else:
        print(f"[{received_at}] OBJECT LEFT      (event #{ev['event_id']})")
        if ev["present_ms"] is not None:
            print(f"    Stayed   : {ev['present_ms'] / 1000:.1f} s".ljust(33) + " [MEASURED]")
    if saved:
        print("    -> saved to CSV")
    else:
        print("    -> NOT saved yet (CSV file problem) - will retry")


# ===================================================== The main "brain" ====

class Reader:
    """Processes lines one by one and remembers what has already been recorded."""

    def __init__(self, logger, verbose=False):
        self.logger = logger
        self.verbose = verbose
        self.seen = set()          # (event type, event ID) already recorded
        self.bad_streak = 0        # malformed lines in a row
        self.any_valid = False     # has at least one good message arrived yet?
        self.stats = {"detected": 0, "left": 0, "duplicates": 0, "malformed": 0}
        self._loop = None          # main event loop (set externally)

    def report_malformed(self, reason, raw):
        """Never discard silently: tell the user what was wrong and show the line."""
        self.stats["malformed"] += 1
        self.bad_streak += 1
        shown = raw if len(raw) <= 160 else raw[:160] + "..."
        print(f"[WARN ] Ignored a bad message: {reason}")
        print(f"        Raw line: {shown!r}")
        if self.bad_streak == BAUD_HINT_AFTER and not self.any_valid:
            print("[HINT ] Several unreadable lines and no valid message yet. "
                  "The baud rate probably does not match the firmware "
                  f"(this program uses {DEFAULT_BAUD} by default; set --baud if different).")

    def handle_line(self, text, received_at, device_id="arduino-uno", device_type="arduino"):
        """Full pipeline for one line of text: parse -> validate -> record -> show."""
        text = text.strip()
        if not text:
            return

        message, error = parse_json(text)
        if error:
            self.report_malformed(error, text)
            return
        result, error = validate_message(message)
        if error:
            self.report_malformed(error, text)
            return

        self.bad_streak = 0
        self.any_valid = True
        kind = result["type"]

        if kind == "READY":
            self._on_ready(result, received_at, device_id, device_type)
        elif kind == "DEBUG":
            if self.verbose:
                print(f"[DEBUG] {text}")
        else:
            self._on_event(result, received_at, device_id, device_type)

    def _on_ready(self, info, received_at, device_id="arduino-uno", device_type="arduino"):
        # "ready" means the Arduino just (re)started, so its event numbers
        # begin again at 1. Forget old IDs so new events are not mistaken
        # for duplicates.
        self.seen.clear()
        print(f"[{received_at}] Arduino ready: {info['firmware']} v{info['version']} "
              "(event numbering restarts at 1)")
        
        # Register in device list for HTTP API
        if http_server:
            http_server.devices[device_id] = {
                "last_seen": received_at,
                "ip": "Serial",
                "events_sent": 0,
                "firmware": info.get('firmware'),
                "version": info.get('version'),
                "device_type": device_type
            }

        # Broadcast ready event to WebSocket clients (thread-safe)
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(ws_manager.broadcast({
                "type": "ready",
                "firmware": info["firmware"],
                "version": info["version"],
                "timestamp": received_at,
                "device_id": device_id,
                "device_type": device_type
            }), self._loop)

    def _on_event(self, ev, received_at, device_id="arduino-uno", device_type="arduino"):
        key = (ev["type"], ev["event_id"])
        if key in self.seen:
            self.stats["duplicates"] += 1
            print(f"[SKIP ] Duplicate {ev['type']} #{ev['event_id']} ignored (already recorded).")
            return
        self.seen.add(key)

        # Update device list statistics
        if http_server:
            if device_id not in http_server.devices:
                http_server.devices[device_id] = {"events_sent": 0, "ip": "Serial", "device_type": device_type}
            http_server.devices[device_id]["events_sent"] += 1
            http_server.devices[device_id]["last_seen"] = received_at

        saved = self.logger.save(build_csv_row(ev, received_at))
        self.stats["detected" if ev["type"] == "OBJECT_DETECTED" else "left"] += 1
        print_event(ev, received_at, saved)
        
        # Broadcast event to WebSocket clients (thread-safe)
        ws_message = {
            "type": "event",
            "event_type": ev["type"],
            "event_id": ev["event_id"],
            "timestamp": received_at,
            "device_id": device_id,
            "device_type": device_type
        }
        if ev["type"] == "OBJECT_DETECTED":
            ws_message.update({
                "material": ev["material"],
                "weight_kg": ev["weight_kg"],
                "distance_cm": ev["distance_cm"],
                "simulated": ev["simulated"]
            })
        else:  # OBJECT_LEFT
            ws_message["present_ms"] = ev["present_ms"]
        
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(ws_manager.broadcast(ws_message), self._loop)

    def print_summary(self):
        s = self.stats
        print("\n----- Summary -----")
        print(f"Detections recorded : {s['detected']}")
        print(f"Exits recorded      : {s['left']}")
        print(f"Duplicates skipped  : {s['duplicates']}")
        print(f"Bad messages        : {s['malformed']}")
        print(f"CSV file            : {self.logger.path}")
        if self.logger.pending:
            print(f"WARNING: {len(self.logger.pending)} record(s) could NOT be written to the CSV.")


# ====================================================== Serial handling ====

def looks_like_arduino(port):
    """Best-effort guess from USB IDs / names (Uno R3 and common clones)."""
    text = f"{port.description} {port.manufacturer or ''}".lower()
    return (port.vid in (0x2341, 0x2A03, 0x1A86, 0x0403)
            or "arduino" in text or "ch340" in text or "usb serial" in text)


def show_ports():
    """Print the serial ports the computer can see, to help choose --port."""
    if list_ports is None:
        print("PySerial is not installed. Run:  pip install pyserial")
        return
    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    if not ports:
        print("No serial ports found.")
        print("  - Is the Arduino plugged in with a DATA-capable USB cable?")
        print("  - Windows: check Device Manager > Ports (COM & LPT).")
        return
    print("Available serial ports:")
    for p in ports:
        guess = "   <-- looks like an Arduino" if looks_like_arduino(p) else ""
        print(f"  {p.device:<14} {p.description}{guess}")
    print("\nTip: unplug the Arduino, list again, plug it back in - the port that "
          "appears is yours.")


def print_open_hint(err):
    text = str(err).lower()
    if "permission" in text or "access is denied" in text or "busy" in text:
        print("        Hint: another program is using the port. Close the Arduino "
              "Serial Monitor / PlatformIO monitor / other terminals.")
        print("        (Linux: you may need to add yourself to the 'dialout' group.)")
    elif "could not open" in text or "no such file" in text or "cannot find" in text:
        print("        Hint: check the port name and the USB cable.")
        show_ports()


def listen(ser, reader, device_id="arduino-uno", device_type="arduino"):
    """
    Read from an open port until an error happens (or Ctrl+C).
    readline() waits at most 1 s, so we regularly get a chance to retry the CSV.
    """
    buffer = b""
    while True:
        chunk = ser.readline()
        if not chunk:                       # 1 s passed with no data
            reader.logger.flush_pending()
            continue

        buffer += chunk
        received_at = now_timestamp()       # stamp as soon as data has arrived

        if not buffer.endswith(b"\n"):      # only part of a line so far
            if len(buffer) > MAX_LINE_BYTES:
                reader.report_malformed("line too long without an end",
                                         buffer[:80].decode("utf-8", errors="replace"))
                buffer = b""
            continue

        line, buffer = buffer, b""
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError:
            reader.report_malformed("not readable text (bad bytes)",
                                     line.decode("utf-8", errors="replace"))
            continue
        reader.handle_line(text, received_at, device_id, device_type)


def run_serial(port, baud, reader, device_id="arduino-uno", device_type="arduino"):
    """Connect, listen, and reconnect forever if the cable/port goes away."""
    last_error = None
    while True:
        try:
            ser = serial.Serial(port, baud, timeout=1)
        except (serial.SerialException, OSError) as err:
            if str(err) != last_error:              # don't repeat the same message
                print(f"[ERROR] Cannot open {port}: {err}")
                print_open_hint(err)
                print(f"        Retrying every {RECONNECT_DELAY_S} s. Press Ctrl+C to stop.")
                last_error = str(err)
            time.sleep(RECONNECT_DELAY_S)
            continue

        last_error = None
        print(f"[INFO ] Connected to {port} at {baud} baud. Listening... (Ctrl+C to stop)")
        print("        Opening the port restarts the Arduino; its 'ready' message "
              "appears after about 2 s.")
        try:
            listen(ser, reader, device_id, device_type)
        except (serial.SerialException, OSError) as err:
            print(f"[ERROR] Serial connection lost: {err}")
            print("        Check the USB cable. Reconnecting...")
        finally:
            try:
                ser.close()
            except Exception:
                pass
        time.sleep(RECONNECT_DELAY_S)


# ========================================================== Test mode ======

def simulated_lines():
    """Fake serial lines in the firmware's real format, plus deliberate bad ones."""
    def line(obj):
        return json.dumps(obj, separators=(",", ":"))

    def detection(seq, dist, material, grams):
        return line({"event": "detection", "seq": seq, "uptime_ms": 1000 * seq,
                     "measured": {"source": "hc-sr04", "distance_cm": dist, "threshold_cm": 20.0},
                     "simulated": {"simulated": True, "material": material, "weight_g": grams}})

    def cleared(seq, present_ms):
        return line({"event": "cleared", "seq": seq, "uptime_ms": 1000 * seq + present_ms,
                     "measured": {"source": "hc-sr04", "present_ms": present_ms}})

    return [
        line({"event": "ready", "firmware": "material-monitor-proto", "version": "0.1.0",
              "uptime_ms": 120}),
        detection(1, 12.5, "Cement Bag", 24350),           # good
        detection(1, 12.5, "Cement Bag", 24350),           # duplicate -> skipped
        cleared(1, 4020),                                   # good
        cleared(1, 4020),                                   # duplicate -> skipped
        "this is not JSON",                                 # reported
        '{"event":"detection","seq":2,"uptime_ms":99',      # cut off -> reported
        line({"event": "detection", "seq": 2}),             # fields missing -> reported
        line({"event": "detection", "seq": 2, "measured": {"distance_cm": -3},
              "simulated": {"simulated": True, "material": "Steel Bar", "weight_g": 9000}}),
        line({"event": "hello"}),                           # unknown event -> reported
        detection(2, 18.3, "Steel Bar", 15800),             # good
        cleared(2, 2500),                                   # good
    ]


def run_simulation(reader):
    print("[TEST ] Simulation mode: no Arduino needed. Using fake serial lines.\n")
    for text in simulated_lines():
        print(f"\n>>> simulated serial line: {text}")
        reader.handle_line(text, now_timestamp(), "simulator", "arduino")
        time.sleep(SIM_DELAY_S)


# ================================================================ Main =====

def parse_args():
    parser = argparse.ArgumentParser(
        description="Read Arduino material-monitor JSON events from USB serial "
                    "and log them to CSV. Runs WebSocket server for live web UI "
                    "and HTTP server for ESP32/ESP8266 devices.",
        epilog="Examples:\n"
               "  python serial_reader.py --list-ports\n"
               "  python serial_reader.py --port COM3\n"
               "  python serial_reader.py --port /dev/ttyACM0\n"
               "  python serial_reader.py --simulate\n"
               "  python serial_reader.py --port COM3 --ws-port 8765 --http-port 8000",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", help="serial port, e.g. COM3 or /dev/ttyACM0")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD,
                        help=f"baud rate (default {DEFAULT_BAUD}, must match the firmware)")
    parser.add_argument("--list-ports", action="store_true",
                        help="show available serial ports and exit")
    parser.add_argument("--simulate", action="store_true",
                        help="test mode: use fake messages instead of an Arduino "
                             "(writes to logs/test_records.csv, not your real CSV)")
    parser.add_argument("--verbose", action="store_true",
                        help="also show 'debug' messages from the firmware")
    parser.add_argument("--ws-port", type=int, default=WS_PORT,
                        help=f"WebSocket server port (default {WS_PORT})")
    parser.add_argument("--ws-host", default="0.0.0.0",
                        help="WebSocket server bind host (default 0.0.0.0)")
    parser.add_argument("--no-ws", action="store_true",
                        help="disable WebSocket server")
    parser.add_argument("--http-port", type=int, default=HTTP_PORT,
                        help=f"HTTP server port for ESP devices (default {HTTP_PORT})")
    parser.add_argument("--http-host", default="0.0.0.0",
                        help="HTTP server bind host (default 0.0.0.0)")
    parser.add_argument("--no-http", action="store_true",
                        help="disable HTTP server for ESP devices")
    parser.add_argument("--device-id", default="arduino-uno",
                        help="device ID for serial connection (default: arduino-uno)")
    parser.add_argument("--device-type", default="arduino", choices=["arduino", "esp32", "esp8266"],
                        help="device type for serial connection (default: arduino)")
    return parser.parse_args()


async def run_serial_async(port, baud, reader, device_id="arduino-uno", device_type="arduino"):
    """Async version of run_serial that yields control to event loop."""
    last_error = None
    while True:
        try:
            ser = serial.Serial(port, baud, timeout=1)
        except (serial.SerialException, OSError) as err:
            if str(err) != last_error:
                print(f"[ERROR] Cannot open {port}: {err}")
                print_open_hint(err)
                print(f"        Retrying every {RECONNECT_DELAY_S} s. Press Ctrl+C to stop.")
                last_error = str(err)
            await asyncio.sleep(RECONNECT_DELAY_S)
            continue

        last_error = None
        print(f"[INFO ] Connected to {port} at {baud} baud. Listening... (Ctrl+C to stop)")
        print("        Opening the port restarts the Arduino; its 'ready' message "
              "appears after about 2 s.")
        try:
            # Run the blocking listen in a thread pool
            await asyncio.to_thread(listen, ser, reader, device_id, device_type)
        except (serial.SerialException, OSError) as err:
            print(f"[ERROR] Serial connection lost: {err}")
            print("        Check the USB cable. Reconnecting...")
        finally:
            try:
                ser.close()
            except Exception:
                pass
        await asyncio.sleep(RECONNECT_DELAY_S)


async def run_simulation_async(reader):
    """Async version of run_simulation."""
    print("[TEST ] Simulation mode: no Arduino needed. Using fake serial lines.\n")
    for text in simulated_lines():
        print(f"\n>>> simulated serial line: {text}")
        reader.handle_line(text, now_timestamp(), "simulator", "arduino")
        await asyncio.sleep(SIM_DELAY_S)


async def main_async(args):
    global http_server
    
    # No port given: help the user find it instead of guessing "COM3".
    if args.list_ports or (not args.port and not args.simulate):
        show_ports()
        if not args.list_ports:
            print("\nNo --port given. Run again with your port, for example:")
            print("  python serial_reader.py --port COM3")
        return 0

    if args.simulate:
        csv_path = TEST_CSV_PATH
        if csv_path.exists():
            csv_path.unlink()       # scratch file only - never the real records
    else:
        if serial is None:
            print("PySerial is not installed. Run:  pip install pyserial")
            return 1
        csv_path = CSV_PATH

    try:
        logger = CsvLogger(csv_path)
    except (OSError, ValueError) as err:
        print(f"[ERROR] Cannot prepare the CSV file: {err}")
        return 1

    reader = Reader(logger, verbose=args.verbose)
    reader._loop = asyncio.get_running_loop()
    print(f"[INFO ] Records will be saved to: {csv_path}")

    # Start WebSocket server if enabled
    ws_task = None
    if not args.no_ws and WEBSOCKETS_AVAILABLE:
        ws_task = asyncio.create_task(
            ws_manager.start_server(args.ws_host, args.ws_port)
        )
        await asyncio.sleep(0.1)
    elif not args.no_ws and not WEBSOCKETS_AVAILABLE:
        print("[WARN ] WebSocket server requested but 'websockets' package not installed.")
        print("        Install with: pip install websockets")

    # Start HTTP server for ESP devices
    http_task = None
    if not args.no_http and AIOHTTP_AVAILABLE:
        http_server = HttpServer(reader, ws_manager, args.http_host, args.http_port)
        http_task = asyncio.create_task(http_server.start())
        await asyncio.sleep(0.1)
    elif not args.no_http and not AIOHTTP_AVAILABLE:
        print("[WARN ] HTTP server requested but 'aiohttp' package not installed.")
        print("        Install with: pip install aiohttp")

    try:
        if args.simulate:
            await run_simulation_async(reader)
        else:
            await run_serial_async(args.port, args.baud, reader, args.device_id, args.device_type)
    except KeyboardInterrupt:
        print("\n[INFO ] Ctrl+C received - stopping.")
    finally:
        logger.flush_pending()
        reader.print_summary()
        if ws_task:
            ws_task.cancel()
            try:
                await ws_task
            except asyncio.CancelledError:
                pass
        if http_server:
            await http_server.stop()
    return 0


def main():
    args = parse_args()
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("\n[INFO ] Ctrl+C received - stopping.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
