"""
Phase 8b probe: can Agent A's TV control work from INSIDE a Docker container on this PC?

It does what servers/device/tv.py does, without pairing or launching anything:
    1. send Wake-on-LAN magic packets (default broadcast + the TV's subnet broadcast)   [skipped with --no-wake]
    2. try a TCP connection to the TV's webOS ports (3001, 3000) for up to 40 s
TV_IP and TV_MAC are read from .env (the folder mounted at /w). Nothing is sent but the magic packet and the
TCP connect (no webOS handshake), so the TV shows nothing.

    docker run --rm -v "${PWD}:/w" python:3.12-slim sh -c "pip install -q wakeonlan && python /w/tools/wol_probe.py"
"""
import socket
import sys
import time
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"


def env() -> dict:
    out = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def answers(ip: str) -> int | None:
    for port in (3001, 3000):
        try:
            with socket.create_connection((ip, port), timeout=1):
                return port
        except OSError:
            continue
    return None


def main() -> int:
    e = env()
    ip, mac = e.get("TV_IP"), e.get("TV_MAC")
    if not ip or not mac:
        print("TV_IP / TV_MAC not found in .env")
        return 2
    print(f"inside: {socket.gethostname()}; TV at {ip}")
    print(f"before: TV answers on port {answers(ip)}" if answers(ip) else "before: TV does not answer (off / standby)")
    if "--no-wake" not in sys.argv:
        from wakeonlan import send_magic_packet
        send_magic_packet(mac)
        send_magic_packet(mac, ip_address=ip.rsplit(".", 1)[0] + ".255")
        print("magic packets sent (default broadcast + subnet broadcast)")
    start = time.monotonic()
    while time.monotonic() - start < 40:
        port = answers(ip)
        if port:
            print(f"RESULT: the TV answers on port {port} after {time.monotonic() - start:.0f} s")
            return 0
        time.sleep(2)
    print("RESULT: no answer within 40 s")
    return 1


if __name__ == "__main__":
    sys.exit(main())
