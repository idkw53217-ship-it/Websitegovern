#!/usr/bin/env python3
"""
PROJECT TRACE - One-Command Launcher
Starts: Python Backend (Serial + WebSocket + HTTP) + Web Server + Browser
"""
import argparse
import subprocess
import sys
import time
import webbrowser
import signal
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent


class Launcher:
    def __init__(self, port, baud, device_id, device_type, ws_port=8765, http_port=8000, web_port=5500, no_browser=False):
        self.port = port
        self.baud = baud
        self.device_id = device_id
        self.device_type = device_type
        self.ws_port = ws_port
        self.http_port = http_port
        self.web_port = web_port
        self.no_browser = no_browser
        self.backend_proc = None
        self.web_proc = None
        self.running = False

    def start_backend(self):
        cmd = [
            sys.executable, str(SCRIPT_DIR / "serial_reader.py"),
            "--port", self.port,
            "--baud", str(self.baud),
            "--ws-port", str(self.ws_port),
            "--http-port", str(self.http_port),
            "--device-id", self.device_id,
            "--device-type", self.device_type
        ]
        print(f"[LAUNCH] Starting backend...")
        self.backend_proc = subprocess.Popen(
            cmd, cwd=SCRIPT_DIR,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1
        )
        time.sleep(2)

    def start_web_server(self):
        cmd = [sys.executable, "-m", "http.server", str(self.web_port)]
        print(f"[LAUNCH] Starting web server on port {self.web_port}")
        self.web_proc = subprocess.Popen(
            cmd, cwd=SCRIPT_DIR,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1
        )
        time.sleep(1)

    def open_browser(self):
        url = f"http://localhost:{self.web_port}/index.html"
        print(f"[LAUNCH] Opening browser: {url}")
        webbrowser.open(url)

    def shutdown(self):
        print("\n[LAUNCH] Shutting down...")
        for name, proc in [("backend", self.backend_proc), ("web", self.web_proc)]:
            if proc and proc.poll() is None:
                print(f"[LAUNCH] Stopping {name}...")
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        print("[LAUNCH] Done.")

    def run(self):
        self.running = True

        def signal_handler(sig, frame):
            self.shutdown()
            sys.exit(0)
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        try:
            self.start_backend()
            self.start_web_server()

            if not self.no_browser:
                self.open_browser()

            print(f"""
============================================================
  PROJECT TRACE - RUNNING
------------------------------------------------------------
  Backend:    WebSocket ws://localhost:{self.ws_port}  HTTP http://localhost:{self.http_port}
  Web UI:     http://localhost:{self.web_port}/index.html
  Arduino:    {self.port} @ {self.baud} baud ({self.device_id})
------------------------------------------------------------
  Press Ctrl+C to stop everything
============================================================
""")

            # Monitor backend output
            if self.backend_proc and self.backend_proc.stdout:
                for line in self.backend_proc.stdout:
                    print(f"[BACKEND] {line.rstrip()}")

        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()


def main():
    parser = argparse.ArgumentParser(
        description="PROJECT TRACE - One-command launcher for full stack",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python start_all.py --port COM5
  python start_all.py --port COM5 --device-id "SITE-A-01"
  python start_all.py --port COM5 --no-browser
  python start_all.py --simulate    (no Arduino needed)
        """
    )
    parser.add_argument("--port", default="COM5", help="Arduino serial port (default: COM5)")
    parser.add_argument("--baud", type=int, default=115200, help="Baud rate (default: 115200)")
    parser.add_argument("--device-id", default="UNO-01", help="Device ID (default: UNO-01)")
    parser.add_argument("--device-type", default="arduino", choices=["arduino", "esp32", "esp8266"], help="Device type (default: arduino)")
    parser.add_argument("--ws-port", type=int, default=8765, help="WebSocket port (default: 8765)")
    parser.add_argument("--http-port", type=int, default=8000, help="HTTP API port (default: 8000)")
    parser.add_argument("--web-port", type=int, default=5500, help="Web UI port (default: 5500)")
    parser.add_argument("--no-browser", action="store_true", help="Don't auto-open browser")
    parser.add_argument("--simulate", action="store_true", help="Run in simulation mode (no Arduino)")

    args = parser.parse_args()

    if args.simulate:
        print("[LAUNCH] Starting SIMULATION mode...")
        subprocess.run([
            sys.executable, str(SCRIPT_DIR / "serial_reader.py"),
            "--simulate", "--ws-port", str(args.ws_port), "--http-port", str(args.http_port)
        ])
        return

    launcher = Launcher(
        port=args.port, baud=args.baud, device_id=args.device_id,
        device_type=args.device_type, ws_port=args.ws_port,
        http_port=args.http_port, web_port=args.web_port, no_browser=args.no_browser
    )
    launcher.run()


if __name__ == "__main__":
    main()