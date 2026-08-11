#!/usr/bin/env python3
"""
omnik-tool — local configuration & status tool for Omnik (Omniksol) string
inverters with a WiFi data-logger module.

The protocol (UDP discovery + TCP 8899 writes) was reverse-engineered from the
old "Omnik Portal" Android app (com.jialeinfo.omniksolar), which Omnik took off
the stores. This tool lets you do the same thing from your computer, with no
cloud and no account.

  * find         UDP-discover Omnik loggers on your LAN
  * status       read live power/today/total/alarm + active country (firmware)
  * countries    list all country/regulation codes with documented limits
  * set-country  change the grid country/regulation standard (persistent)
  * set-voltage / set-frequency / set-power   change a protection threshold
  * clear-data   reset the energy counters
  * fault-remove clear a fault
  * monitor      poll live status every N seconds

WARNING / DISCLAIMER
--------------------
Changing the country or protection thresholds alters the inverter's grid
compliance settings. Omnik does not support this and it can affect the
certification/registration of your installation and your insurance. You do
this entirely at your own risk, for your own equipment. Several "custom"
thresholds (voltage/frequency/power) set via the app are NOT persistent and are
lost the next time the inverter powers down at night — only the country setting
sticks. Always verify against your local grid code before relying on it.

Requires: Python 3.8+ (standard library only — no pip install needed).
"""

import argparse
import os
import re
import socket
import struct
import sys
import time
import urllib.request

__version__ = "0.1.0"

# --------------------------------------------------------------------------- #
# Protocol constants (from the Omnik Portal app)
# --------------------------------------------------------------------------- #
TCP_PORT = 8899                       # inverter write/read port
UDP_PORT = 48899                      # WiFi-module discovery port
UDP_MAGIC = b"WIFIKIT-214028-READ"    # discovery probe

# Country/regulation command header (Safety Regulations)
CMD_REGULATION = "3a 3a 01 00 00 01 13 15"

# Other commands (see Setting_ParameterUtils in the app)
CMD_MIN_VOLTAGE = "3a 3a 01 00 00 01 12 04"
CMD_MAX_VOLTAGE = "3a 3a 01 00 00 01 12 05"
CMD_MIN_FREQ    = "3a 3a 01 00 00 01 12 06"
CMD_MAX_FREQ    = "3a 3a 01 00 00 01 12 07"
CMD_MAX_POWER   = "3a 3a 01 00 00 01 13 0b"
CMD_CLEAR_DATA  = "3a 3a 01 00 00 01 13 00 00 00 89"
CMD_REMOVE      = "3a 3a 01 00 00 01 12 10 02 00 00 00 9a"

# --------------------------------------------------------------------------- #
# Country table. value == the one byte written to encode the regulation.
# NOTE: the actual grid behaviour each code activates lives in the inverter
# firmware and is NOT exposed/readable through this interface and NOT publicly
# documented by Omnik. So the "notes" below only label the standard/name — they
# make NO claim about specific voltage/frequency limits. If you want to know
# how a code behaves in practice for grid-related issues, select it and observe
# your own inverter. You are responsible for the consequences.
# --------------------------------------------------------------------------- #
COUNTRIES = [
    # value, name, notes (naming only — no limits)
    (0,  "cItaly",             ""),
    (1,  "cGermany4105",       "VDE-AR-N 4105 (German grid standard)"),
    (2,  "cGermany0126",       "VDE 0126-1-1 (older German standard)"),
    (3,  "cSpain",             ""),
    (4,  "cGreeceMainland",    ""),
    (5,  "cPortugal",          ""),
    (6,  "cBelgium",           ""),
    (7,  "cItalianSpecial",    ""),
    (8,  "cEnglandG83",        ""),
    (9,  "cEnglandG59",        ""),
    (10, "cAustralian",        ""),
    (11, "cChina",             ""),
    (12, "cGermanyBDEW",       "BDEW guideline (older German standard)"),
    (13, "cDanmark",           ""),
    (14, "cGreeceIsland",      ""),
    (15, "cCzech",             ""),
    (16, "cSlovak",            ""),
    (17, "cHolland",           "NL grid standard"),
    (18, "cSweden",            ""),
    (19, "cBulgaria",          ""),
    (20, "cFrance",            ""),
    (21, "cBrazil",            ""),
    (22, "cEnglandG59\N{en dash}240V", ""),
    (23, "cHolland",           "NL grid standard (2nd entry in the app's list)"),
    (24, "cSouthAfrica",       ""),
    (25, "cDenmark",           ""),
    (26, "cIsrael",            ""),
    (27, "cAustria",           ""),
    (28, "cThailandMEA",       ""),
    (29, "cMauritius",         ""),
    (30, "cMexico",            ""),
    (31, "cRomania",           ""),
    (32, "cPhilippines",       ""),
    (33, "cThailandPEA",       ""),
    (34, "cMalaysia",          ""),
    (35, "cTunisia",           ""),
    (36, "cIreland",           ""),
    (37, "cBrunei",            ""),
    (38, "cTaiwan",            ""),
    (39, "cIndia",             ""),
    (40, "cErgon",             ""),
    (41, "cEnergex",           ""),
    (42, "cSriLanka",          ""),
    (43, "cPoland",            ""),
    (44, "cChile",             ""),
    (45, "cHungary",           ""),
    (46, "cChina2",            ""),
    (47, "cVietnam",           ""),
    (48, "cNew Zealand",       ""),
    (49, "cSwitzerland",       ""),
]
COUNTRY_BY_VALUE = {v: (v, n, note) for v, n, note in COUNTRIES}


# --------------------------------------------------------------------------- #
# Low-level protocol helpers
# --------------------------------------------------------------------------- #
def _lowhex(s):
    n = len(s)
    if n < 1:
        return ""
    if n != 1:
        return s[-2:] if n > 2 else s
    return "0" + s


def _sumhex(hexstr):
    return _lowhex(hex(sum(int(x, 16) for x in hexstr.split()))[2:])


def _int_to_hex_bytes(value, base):
    h = hex(int(value))[2:].zfill(2 if base == 16 else 4)
    return [h[i:i + 2] for i in range(0, len(h), 2)]


def build_country_command(value):
    """Return the '3a 3a ... 15 <len> <value> 00 <cs>' command for a regulation."""
    value = int(value)
    payload = "01 %02x 00" % value
    return "%s %s %s" % (CMD_REGULATION, payload, _sumhex(CMD_REGULATION + " " + payload))


def build_threshold_command(cmd, value, base, multiplier=1):
    """Build a 'combined' command for the raw voltage/freq/power edits."""
    val = int(float(value) * multiplier)
    bytes_ = _int_to_hex_bytes(val, base)
    low = _lowhex(hex(1 if len(str(val)) < 3 else 2)[2:])
    head = "%s %s %s" % (cmd, low, " ".join(bytes_))
    return "%s 01 %s" % (head, _sumhex(head))


def build_frame(sn, cmd_hex):
    """Wrap a command into the full '68 ... 16' TCP frame."""
    hexsn = hex(int(sn))[2:]
    if len(hexsn) % 2:
        hexsn = "0" + hexsn
    rev = " ".join(hexsn[i:i + 2] for i in range(len(hexsn) - 2, -1, -2))
    body = "41 b1 %s %s 05 01 01 %s" % (rev, rev, cmd_hex)
    body = "%s %s" % (_lowhex(hex(len(cmd_hex.split()) + 3)[2:]), body)
    return "68 %s %s 16" % (body, _sumhex(body))


def frame_to_bytes(hexframe):
    return bytes(int(b, 16) for b in hexframe.split())


def send_tcp(ip, frame_bytes, timeout=6, read_timeout=3):
    """Send a frame to the inverter over TCP 8899 and return raw response bytes."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect((ip, TCP_PORT))
    s.sendall(frame_bytes)
    resp = b""
    s.settimeout(read_timeout)
    try:
        while True:
            chunk = s.recv(1024)
            if not chunk:
                break
            resp += chunk
    except socket.timeout:
        pass
    finally:
        s.close()
    return resp


# --------------------------------------------------------------------------- #
# Discovery (UDP)
# --------------------------------------------------------------------------- #
def _ifconfig_broadcasts():
    """Gather IPv4 broadcast addresses from ifconfig (macOS/Linux)."""
    addrs = set()
    try:
        import subprocess
        out = subprocess.run(["ifconfig"], capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return addrs
    rx = re.compile(r"\binet\s+\S+.*?\bbroadcast\s+(\S+)")
    for m in re.finditer(rx, out):
        addrs.add(m.group(1))
    return addrs


def local_ip_and_broadcast():
    """Best-effort local IPv4 + subnet broadcast addresses."""
    ip = None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = None
    finally:
        s.close()
    broadcasts = _ifconfig_broadcasts()
    if ip and "." in ip:
        broadcasts.add(ip[:ip.rfind(".") + 1] + "255")  # /24-style
    broadcasts.add("255.255.255.255")
    return ip, sorted(broadcasts)


def discover(timeout=6, targets=None):
    """Broadcast the magic UDP probe and collect ip/mac/sn replies."""
    so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    so.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    so.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    so.settimeout(timeout)
    try:
        so.bind(("", UDP_PORT))
    except OSError:
        so.close()
        # another process may hold 48899; try ephemeral
        so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        so.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        so.settimeout(timeout)
        so.bind(("", 0))

    _, broadcasts = local_ip_and_broadcast()
    if not targets:
        targets = broadcasts

    for t in targets:
        try:
            so.sendto(UDP_MAGIC, (t, UDP_PORT))
        except OSError:
            pass

    found, end, seen = [], time.time() + timeout, set()
    while time.time() < end:
        try:
            data, addr = so.recvfrom(2048)
        except socket.timeout:
            break
        text = data.decode(errors="replace").strip()
        if text == UDP_MAGIC.decode():
            continue  # our own echo
        parts = text.split(",")
        if len(parts) == 3:
            key = tuple(parts[:3])
            if key not in seen:
                seen.add(key)
                found.append({"ip": parts[0], "mac": parts[1], "sn": parts[2]})
    so.close()
    return found


# --------------------------------------------------------------------------- #
# Status via the WiFi-module HTTP endpoint
# --------------------------------------------------------------------------- #
def fetch_status(ip, timeout=5):
    """GET js/status.js and parse webData into a dict."""
    url = "http://%s/js/status.js" % ip
    with urllib.request.urlopen(url, timeout=timeout) as r:
        js = r.read().decode(errors="replace")
    m = re.search(r'webData\s*=\s*"([^"]*)"', js)
    if not m:
        raise RuntimeError("could not find webData in %s" % url)
    fields = m.group(1).split(",")
    # fields: 0 sn,1 msVN,2 ssVN,3 pv_type,4 rate_p,5 now_p,6 today_e,7 total_e,8 alarm,9 utime
    def f(i, d=""):
        return fields[i] if i < len(fields) else d

    fw = f(1)
    code = fw.split("-")[0] if fw else ""
    return {
        "serial": f(0),
        "firmware": fw,
        "country_fw_code": code,
        "slave_fw": f(2),
        "pv_type": f(3),
        "rated_w": f(4),
        "now_w": f(5),
        "today_kwh": (int(f(6) or 0) / 100.0),
        "total_kwh": (int(f(7) or 0) / 10.0),
        "alarm": f(8),
        "utime": f(9),
    }


def country_from_code(code):
    """Best-effort map a firmware country code to a table entry."""
    code = (code or "").upper()
    if code.startswith("DE"):
        return "Germany"
    if code.startswith("BE"):
        return "Belgium"
    if code.startswith("161") or code.startswith("N161"):
        return "Holland (N161)"
    if code.startswith("NL"):
        return "Holland"
    return code or "unknown"


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #
def action_find(args):
    print("Scanning for Omnik loggers (UDP %s)...\n" % UDP_PORT)
    found = discover(timeout=args.timeout)
    if not found:
        print("No Omnik loggers found. Make sure you are on the same LAN/2.4 GHz "
              "network as the inverter and try again.")
        return 1
    print("%-16s %-18s %s" % ("IP", "MAC", "SN"))
    for d in found:
        print("%-16s %-18s %s" % (d["ip"], d["mac"], d["sn"]))
    return 0


def action_status(args):
    st = fetch_status(args.ip, timeout=args.timeout)
    print("IP               : %s" % args.ip)
    print("Serial           : %s" % st["serial"])
    print("Type             : %s (rated %s W)" % (st["pv_type"], st["rated_w"]))
    print("Main firmware    : %s" % st["firmware"])
    print("Active country   : %s  (firmware code: %s)"
          % (country_from_code(st["country_fw_code"]), st["country_fw_code"]))
    print("Now              : %s W" % st["now_w"])
    print("Today            : %.2f kWh" % st["today_kwh"])
    print("Total            : %.2f kWh" % st["total_kwh"])
    print("Alarm            : %s%s" % (st["alarm"] or "none",
                                       ("  (grid voltage/frequency out of range)"
                                        if st["alarm"].startswith("F1") else "")))
    return 0


def action_countries(args):
    print("%-4s %-16s %s" % ("val", "name", "notes (naming only — behaviour is not exposed/readable)"))
    print("-" * 80)
    for v, name, note in COUNTRIES:
        print("%-4d %-16s %s" % (v, name, note))
    print("\nValue == the one byte written to the inverter. What each code actually")
    print("does lives in the inverter firmware and is not publicly documented nor")
    print("readable via this tool. To find out how a code behaves in practice for")
    print("grid-related problems, select it and observe your own inverter.")
    return 0


def _resolve_country(kind):
    if kind.isdigit():
        v = int(kind)
        if v not in COUNTRY_BY_VALUE:
            sys.exit("unknown country value %d — run 'countries' to list them" % v)
        return v
    for v, name, _note in COUNTRIES:
        if name.lower() == kind.lower():
            return v
    sys.exit("unknown country '%s' — run 'countries' to list them" % kind)


def action_set_country(args):
    sn = args.sn
    value = _resolve_country(args.country)
    cmd = build_country_command(value)
    frame = build_frame(sn, cmd)
    print("Setting country value %d (%s) -> %s" % (
        value, COUNTRY_BY_VALUE[value][1], args.ip))
    print("  frame: %s" % frame)
    resp = send_tcp(args.ip, frame_to_bytes(frame), timeout=args.timeout)
    if not resp:
        print("No TCP response (the write may still have applied — check 'status').")
    time.sleep(args.wait)
    st = fetch_status(args.ip, timeout=args.timeout)
    print("\nVerify by live status (firmware country code is the ground truth):")
    print("  firmware code: %s -> %s" % (
        st["country_fw_code"], country_from_code(st["country_fw_code"])))
    print("  now=%s W  today=%.2f kWh  alarm=%s" % (
        st["now_w"], st["today_kwh"], st["alarm"] or "none"))
    print("\nNOTE: country changes to a foreign grid standard are not supported by "
          "Omnik and affect grid-compliance/certification. You are solely responsible.")
    return 0


def action_set_threshold(args):
    # max AC voltage: base10, x10 ; min voltage x10 ; freq x100 ; power base16 no mult
    if args.kind == "max-voltage":
        cmd, base, mult = CMD_MAX_VOLTAGE, 10, 10
    elif args.kind == "min-voltage":
        cmd, base, mult = CMD_MIN_VOLTAGE, 10, 10
    elif args.kind == "max-frequency":
        cmd, base, mult = CMD_MAX_FREQ, 10, 100
    elif args.kind == "min-frequency":
        cmd, base, mult = CMD_MIN_FREQ, 10, 100
    elif args.kind == "max-power":
        cmd, base, mult = CMD_MAX_POWER, 16, 1
    else:
        sys.exit("unknown threshold kind")
    cmdhex = build_threshold_command(cmd, args.value, base, mult)
    frame = build_frame(args.sn, cmdhex)
    print("Setting %s -> %s on %s" % (args.kind, args.value, args.ip))
    print("  frame: %s" % frame)
    resp = send_tcp(args.ip, frame_to_bytes(frame), timeout=args.timeout)
    if not resp:
        print("No TCP response.")
    print("\nWARNING: custom voltage/frequency/power edits set via this path are "
          "generally NOT persistent — they are lost after the inverter powers down "
          "at night. The country setting is the persistent one. Verify before relying.")
    return 0


def action_clear(args):
    frame = build_frame(args.sn, CMD_CLEAR_DATA)
    resp = send_tcp(args.ip, frame_to_bytes(frame), timeout=args.timeout)
    print("Clear-data sent. TCP response bytes: %s" % (
        " ".join("%02x" % b for b in resp) if resp else "none"))
    return 0


def action_fault_remove(args):
    frame = build_frame(args.sn, CMD_REMOVE)
    resp = send_tcp(args.ip, frame_to_bytes(frame), timeout=args.timeout)
    print("Fault-remove sent. TCP response bytes: %s" % (
        " ".join("%02x" % b for b in resp) if resp else "none"))
    return 0


def action_monitor(args):
    try:
        while True:
            ts = time.strftime("%H:%M:%S")
            try:
                st = fetch_status(args.ip, timeout=args.timeout)
            except Exception as e:
                # transient read failure (timeout, network blip): report and
                # keep polling instead of crashing the whole monitor
                print("%s  <status read failed: %s>" % (ts, e), flush=True)
                time.sleep(args.interval)
                continue
            alarm = st["alarm"] or "none"
            print("%s  now=%5s W  today=%6.2f kWh  total=%9.2f kWh  fw=%s  alarm=%s"
                  % (ts, st["now_w"], st["today_kwh"], st["total_kwh"],
                     st["country_fw_code"], alarm), flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nstopped")
        return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main():
    p = argparse.ArgumentParser(prog="omnik", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp, need_sn=True, default_ip=None):
        if default_ip:
            sp.add_argument("ip", help="inverter/data-logger IP (e.g. 10.0.0.135)")
        if need_sn:
            sp.add_argument("--sn", required=True,
                            help="logger serial number (run 'find' to get it)")
        sp.add_argument("-t", "--timeout", type=float, default=6, help="socket timeout s")

    sp = sub.add_parser("find", help="discover Omnik loggers on the LAN")
    sp.add_argument("--timeout", type=float, default=6)

    sp = sub.add_parser("status", help="live status + active country")
    add_common(sp, need_sn=False, default_ip=True)

    sub.add_parser("countries", help="list country codes + documented limits")

    sp = sub.add_parser("set-country", help="change grid country (persistent)")
    add_common(sp, need_sn=True, default_ip=True)
    sp.add_argument("country", help="country name (case-insensitive) or value (0-49)")
    sp.add_argument("--wait", type=float, default=2, help="seconds to wait before verify")

    sp = sub.add_parser("set-threshold", help="change a protection threshold")
    add_common(sp, need_sn=True, default_ip=True)
    sp.add_argument("kind", choices=["max-voltage", "min-voltage",
                                     "max-frequency", "min-frequency", "max-power"])
    sp.add_argument("value", help="e.g. 253 (V), 5000 (W)")

    sp = sub.add_parser("clear-data", help="reset energy counters")
    add_common(sp, need_sn=True, default_ip=True)

    sp = sub.add_parser("fault-remove", help="clear a fault")
    add_common(sp, need_sn=True, default_ip=True)

    sp = sub.add_parser("monitor", help="poll live status")
    add_common(sp, need_sn=False, default_ip=True)
    sp.add_argument("-i", "--interval", type=float, default=5)

    args = p.parse_args()
    dispatch = {
        "find": action_find,
        "status": action_status,
        "countries": action_countries,
        "set-country": action_set_country,
        "set-threshold": action_set_threshold,
        "clear-data": action_clear,
        "fault-remove": action_fault_remove,
        "monitor": action_monitor,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
