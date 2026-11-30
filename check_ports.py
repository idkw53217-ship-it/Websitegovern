import serial.tools.list_ports

ports = serial.tools.list_ports.comports()
if not ports:
    print("No ports found")
else:
    for p in ports:
        print(f"{p.device}: {p.description} [VID={p.vid}, PID={p.pid}]")