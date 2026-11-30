# 🚀 PROJECT TRACE - QUICK START GUIDE

Follow these steps to start the monitoring system.

## 1️⃣ Pre-Flight Setup
1.  **Hardware**: Plug in your **Arduino Uno** to your USB port (usually `COM5`).
2.  **Wiring**: 
    *   HC-SR04 **TRIG** ➔ Arduino **D9**
    *   HC-SR04 **ECHO** ➔ Arduino **D10**
    *   VCC ➔ 5V, GND ➔ GND
3.  **Close Old Apps**: Make sure the Arduino Serial Monitor or any old Python terminals are **CLOSED**.

## 2️⃣ How to Start the Machine
Open **one** terminal (Command Prompt or PowerShell) and run:

```cmd
cd c:\Users\johny\Downloads\ITE
python start_all.py --port COM5
```

**This command automatically starts:**
*   ✅ **Python Backend** (Serial Listener + WebSocket + HTTP Server)
*   ✅ **Web Server** (Host for the HTML files)
*   ✅ **Your Browser** (Opens the dashboard automatically)

---

## 3️⃣ How to Stop
To turn everything off, go to the terminal and press:
**`Ctrl + C`**

---

## 🛠️ Troubleshooting: "Access is Denied"
If you see an error saying `COM5 Access is denied`, a previous process is still holding the port. Run this command to clear it:

```cmd
taskkill /f /im python.exe
```
Then run the `python start_all.py --port COM5` command again.

---

## 📝 Today's Progress Report (Nov 21, 2026)
*   **Persistent Feed**: Fixed the live feed so last 5 detections stay visible (even after object leaves).
*   **CCTV Stream**: Added a Live CCTV Feed card to the dashboard that auto-detects ESP32-CAMs.
*   **One-Command Launch**: Created `start_all.py` to simplify the starting process.
*   **Registry Fix**: Devices now show as "Online" in the UI as soon as they send data.
*   **Clean Documentation**: Created `PROJECT_GUIDE.md` for full technical handoff.
