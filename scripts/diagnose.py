#!/usr/bin/env python3
"""IrisPhone diagnostics: explains the iPhone's battery gauge and its panic/reset reports.

Called by irisphone.sh:
  diagnose.py battery <dir>          <dir> holds gauge.plist (ioreg AppleSmartBattery),
                                     level.plist and device.plist (ideviceinfo -x)
  diagnose.py panics <dir> [count]   <dir> holds the reports copied by idevicecrashreport
Standard library only (runs on a bare Ubuntu).
"""
import json
import os
import plistlib
import re
import sys
from datetime import datetime


def load_plist(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return {}
    # idevicediagnostics may print a line before the XML.
    start = data.find(b"<?xml")
    if start < 0:
        start = data.find(b"<plist")
    if start < 0:
        return {}
    try:
        return plistlib.loads(data[start:])
    except Exception:
        return {}


def num(d, *keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            return v
    return None


def line(label, value, note=""):
    if value is None or value == "":
        return
    print(f"  {label:<24} {value}{('   ' + note) if note else ''}")


# --------------------------------------------------------------------------- battery

def battery(folder):
    raw = load_plist(os.path.join(folder, "gauge.plist"))
    g = raw.get("IORegistry", raw) if isinstance(raw, dict) else {}
    if not g:
        print("error: the iPhone did not return battery data (locked? not trusted? try: irisphone pair)")
        return 1
    bd = g.get("BatteryData") if isinstance(g.get("BatteryData"), dict) else {}
    life = bd.get("LifetimeData") if isinstance(bd.get("LifetimeData"), dict) else {}
    level = load_plist(os.path.join(folder, "level.plist"))
    dev = load_plist(os.path.join(folder, "device.plist"))

    # Recent iOS only fills these inside BatteryData.
    design = num(g, "DesignCapacity") or num(bd, "DesignCapacity")
    nominal = num(g, "NominalChargeCapacity") or num(bd, "NominalChargeCapacity")
    raw_max = num(g, "AppleRawMaxCapacity") or num(bd, "AppleRawMaxCapacity", "FullChargeCapacity")
    pct_apple = num(bd, "MaximumCapacityPercent")  # iPhone 15+ / recent iOS: what Settings shows
    cycles = num(g, "CycleCount") or num(bd, "CycleCount")
    temp = num(g, "Temperature")
    volt = num(g, "Voltage", "AppleRawBatteryVoltage")
    amps = num(g, "InstantAmperage", "Amperage")
    charge = num(level, "BatteryCurrentCapacity") or num(g, "CurrentCapacity")
    max_t = num(life, "MaximumTemperature")
    min_t = num(life, "MinimumTemperature")
    ra = num(bd, "WeightedRa")

    health = None
    if pct_apple:
        health = float(pct_apple)
    elif design and (nominal or raw_max):
        health = 100.0 * (nominal or raw_max) / design
    raw_pct = 100.0 * raw_max / design if design and raw_max else None

    name = dev.get("DeviceName", "")
    model = dev.get("ProductType", "")
    ios = dev.get("ProductVersion", "")
    print(f"Battery of {name or 'iPhone'}" + (f" ({model}, iOS {ios})" if model else ""))
    print()
    line("Health (max capacity)", f"{health:.1f} %" if health is not None else None,
         "as shown by Apple" if pct_apple else "full charge / design capacity")
    line("Full charge", f"{nominal or raw_max} mAh" if (nominal or raw_max) else None,
         f"design: {design} mAh" if design else "")
    if raw_pct is not None and nominal and abs(raw_pct - (health or 0)) > 2:
        line("Raw max capacity", f"{raw_max} mAh ({raw_pct:.0f} %)", "gauge estimate before iOS corrections")
    boot_v = num(g, "BootVoltage")
    line("Voltage at last boot", f"{boot_v / 1000:.2f} V" if boot_v else None)
    line("Charge cycles", cycles)
    line("Current charge", f"{charge} %" if charge is not None else None)
    state = []
    if g.get("ExternalConnected"):
        state.append("plugged in")
    if g.get("IsCharging"):
        state.append("charging")
    elif g.get("ExternalConnected"):
        state.append("not charging")
    if g.get("FullyCharged"):
        state.append("full")
    line("State", ", ".join(state) or "on battery")
    line("Temperature now", f"{temp / 100:.1f} °C" if temp is not None else None)
    if max_t is not None or min_t is not None:
        def c(v):
            # LifetimeData is in tenths of °C on most models.
            return f"{v / 10:.0f} °C" if v is not None and abs(v) > 100 else (f"{v} °C" if v is not None else "?")
        line("Temperature (lifetime)", f"{c(min_t)} → {c(max_t)}")
    line("Voltage", f"{volt / 1000:.2f} V" if volt else None)
    line("Current", f"{amps} mA" if amps is not None else None, "negative = draining")
    line("Internal resistance", f"{ra}" if ra is not None else None, "WeightedRa, higher = older cell")
    line("Battery serial", g.get("Serial") or bd.get("Serial"))

    # Verdict: plain-language reasons the battery may be the problem.
    print()
    notes = []
    if health is not None:
        if health < 80:
            notes.append(f"Health {health:.0f} % is under 80 %: the battery is worn, iOS may slow the phone "
                         "and it can shut down suddenly. Replacing it is recommended.")
        elif health < 85:
            notes.append(f"Health {health:.0f} % is getting low (replacement advised under 80 %).")
    if cycles is not None:
        m = re.match(r"iPhone(\d+),(\d+)", model)
        # iPhone 15 and later (iPhone15,4 onwards) are rated for 1000 cycles, older ones for 500.
        limit = 1000 if m and (int(m.group(1)), int(m.group(2))) >= (15, 4) else 500
        if cycles >= limit:
            notes.append(f"{cycles} cycles: past Apple's rated {limit} cycles for this model.")
    if temp is not None and temp / 100 >= 40:
        notes.append(f"The battery is hot right now ({temp / 100:.0f} °C): heat drains it and wears it faster.")
    if volt and volt < 3500 and (charge or 0) > 20:
        notes.append("Voltage is low for the charge shown: sign of a weak cell (sudden shutdowns likely).")
    if g.get("ExternalConnected") and not g.get("IsCharging") and not g.get("FullyCharged") and (charge or 0) < 80:
        notes.append("Plugged in but not charging (cable, charger, heat or 'Optimized Charging').")
    pf = num(g, "PermanentFailureStatus") or num(bd, "PermanentFailureStatus")
    if pf:
        notes.append(f"The gauge reports a permanent failure (status {pf}): the battery must be replaced.")
    if not notes:
        notes.append("Nothing alarming in the gauge. If the phone still dies or restarts, run: irisphone panics")
    for n in notes:
        print(f"  • {n}")
    return 0


# --------------------------------------------------------------------------- panics

# (pattern in the report, plain-language meaning)
CAUSES = [
    (r"thermalmonitord", "thermal: the phone overheated, or a temperature sensor (often the battery's) is not answering"),
    (r"missing sensor", "missing sensor: a part is not detected (battery, charging port or screen flex); classic after a repair or with a faulty part"),
    (r"gas ?gauge|AppleSmartBattery|battery", "battery gauge: the battery or its connector misbehaved"),
    (r"\bPMU\b|power management|brownout|undervolt|UVLO", "power: voltage dropped (a worn battery under load is the usual cause)"),
    (r"\bSMC\b|AppleSMC|\bAOP\b|\bSEP\b", "coprocessor (SMC/AOP/SEP) crashed: hardware or firmware fault"),
    (r"\bi2c\b|\bspmi\b", "a chip bus (I2C/SPMI) failed: often a damaged or disconnected part"),
    (r"\bnand\b|ANS2|apfs|\bnvme\b", "storage: the flash storage or filesystem had a problem"),
    (r"userspace watchdog|watchdog", "watchdog: iOS froze and restarted itself (often software, sometimes failing hardware)"),
]

# Sensor names seen in "Missing sensor(s): ..." panics and the part that usually carries them.
SENSORS = {
    "TG0B": "battery (its temperature sensor): battery or battery connector",
    "TG0V": "battery (its temperature sensor): battery or battery connector",
    "mic1": "charging port flex (bottom microphone)",
    "mic2": "charging port flex / top microphone",
    "prs0": "barometer, on the charging port flex on many models",
    "PRS0": "barometer, on the charging port flex on many models",
    "TP0Z": "front camera / power button flex",
}


# "Boot faults:" codes of ResetCounter reports (why the phone restarted).
BOOT_FAULTS = [
    (r"uvlo|\buv\b", "power: the battery voltage collapsed (undervoltage) and the phone cut out"),
    (r"btn_rst|btn_seq_reset", "forced restart with the buttons"),
    (r"wdog", "hardware watchdog: the phone froze and the chip reset it"),
    (r"thermal|therm", "thermal: overheated"),
]


def explain(text):
    m = re.search(r"Boot faults:\s*(.+)", text)
    if m:
        faults = m.group(1)
        for pat, meaning in BOOT_FAULTS:
            if re.search(pat, faults, re.IGNORECASE):
                return meaning
    m = re.search(r"missing sensor\(s\):\s*([A-Za-z0-9 ,]+)", text, re.IGNORECASE)
    if m:
        names = [n for n in re.split(r"[ ,]+", m.group(1).strip()) if n]
        parts = [f"{n} = {SENSORS[n]}" for n in names if n in SENSORS]
        if parts:
            return "missing sensor: " + "; ".join(parts)
    for pat, meaning in CAUSES:
        if re.search(pat, text, re.IGNORECASE):
            return meaning
    return None


def read_report(path):
    """Returns (date, title, text) for an .ips (JSON header line + JSON body) or plain report."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError:
        return None
    header, _, body = content.partition("\n")
    title, when, text = "", "", content
    try:
        h = json.loads(header)
        when = h.get("timestamp", "")
        title = h.get("bug_type", "")
        try:
            b = json.loads(body)
            text = b.get("panicString") or b.get("reason") or body
            if isinstance(text, (dict, list)):
                text = json.dumps(text)
        except ValueError:
            text = body
    except ValueError:
        pass
    if not when:
        m = re.search(r"(\d{4}-\d{2}-\d{2})[-_ ](\d{2})(\d{2})(\d{2})", os.path.basename(path))
        if m:
            when = f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}"
        else:
            when = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")
    return when, title, text


def first_line(text):
    m = re.search(r"Boot faults:\s*(.+)", str(text))
    if m:
        return "Boot faults: " + m.group(1).strip()[:140]
    for l in str(text).splitlines():
        l = l.strip().strip('"')
        if l:
            return l[:160]
    return ""


def parse_time(s):
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def low_battery_times(folder):
    out = []
    for root, _, files in os.walk(folder):
        for f in files:
            m = re.match(r"LowBatteryLog-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})(\d{2})", f)
            if m:
                out.append(datetime.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}", "%Y-%m-%d %H:%M:%S"))
    return out


def panics(folder, count):
    found = []
    for root, _, files in os.walk(folder):
        for f in files:
            low = f.lower()
            if low.startswith(("panic-", "panicfull", "panic_full")) or "panic" in low or low.startswith("resetcounter"):
                found.append(os.path.join(root, f))
    if not found:
        print("No panic report on the iPhone: no recent kernel crash or forced restart was recorded.")
        print("(Settings > Privacy & Security > Analytics & Improvements > Analytics Data lists them too.)")
        return 0
    reports = []
    for p in found:
        r = read_report(p)
        if r:
            reports.append((r[0], p, r[1], r[2]))
    reports.sort(reverse=True)
    print(f"{len(reports)} panic/reset report(s) on the iPhone. Most recent first:\n")
    tally = {}
    for when, path, _, text in reports[:count]:
        cause = explain(text)
        tally[cause] = tally.get(cause, 0) + 1
        print(f"  {str(when)[:19]}  {os.path.basename(path)}")
        print(f"      {first_line(text)}")
        if cause:
            print(f"      → {cause}")
    for when, path, _, text in reports[count:]:
        cause = explain(text)
        tally[cause] = tally.get(cause, 0) + 1
    print()
    lows = low_battery_times(folder)
    after_low = 0
    for when, _, _, _ in reports:
        t = parse_time(when)
        if t and any(0 <= (t - l).total_seconds() <= 600 for l in lows):
            after_low += 1
    if lows:
        print(f"{len(lows)} low-battery log(s); {after_low} of the {len(reports)} restarts came within 10 minutes of one.")
        if after_low * 2 >= len(reports):
            print("Conclusion: the phone restarts when the battery runs low. A worn battery can't hold the voltage "
                  "under load: replace the battery (check `irisphone battery`).")
            print(f"\nFull reports: {folder}")
            return 0
    known = {k: v for k, v in tally.items() if k}
    if known:
        top = max(known, key=known.get)
        print(f"Most frequent cause ({known[top]}/{len(reports)}): {top}.")
    if any("battery" in k or k.startswith("power") for k in known):
        print("Battery or power is involved: check `irisphone battery`.")
    print(f"\nFull reports: {folder}")
    return 0


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    if argv[1] == "battery":
        return battery(argv[2])
    if argv[1] == "panics":
        return panics(argv[2], int(argv[3]) if len(argv) > 3 else 10)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
