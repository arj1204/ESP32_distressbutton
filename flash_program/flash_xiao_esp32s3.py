#!/usr/bin/env python3
"""
flash_xiao_esp32s3.py - flash app .bin + a LittleFS image (config.txt) to a
Seeed Studio XIAO ESP32S3 using esptool.

What it does
------------
1. Writes the application .bin at 0x10000.
2. Builds a LittleFS image containing /config.txt and writes it to the
   filesystem partition. The partition offset/size are read from the partition
   table that is already on the board (0x8000), so it matches whatever
   partition scheme your firmware was built with. If the table cannot be read
   it falls back to the Arduino "default_8MB" layout (0x670000, 0x180000).

The bootloader and partition table are left alone, so the board must have been
flashed with a full image at least once before.

Examples
--------
  python flash_xiao_esp32s3.py firmware.bin
  python flash_xiao_esp32s3.py firmware.bin --config my_config.txt
  python flash_xiao_esp32s3.py firmware.bin --port COM5
  python flash_xiao_esp32s3.py --fs-only                 # only update config.txt
  python flash_xiao_esp32s3.py firmware.bin --app-only   # only the application
  python flash_xiao_esp32s3.py                           # file dialog for the .bin

Note: writing the filesystem replaces the WHOLE partition, so any other files
that your firmware created on LittleFS are lost. Only /config.txt is present
afterwards.
"""

import argparse
import importlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

CHIP = "esp32s3"
APP_OFFSET = 0x10000
PT_OFFSET = 0x8000
PT_SIZE = 0xC00
FS_BLOCK = 4096

# Arduino-ESP32 "default_8MB" layout (XIAO ESP32S3 has 8 MB flash), used as fallback
FALLBACK_FS_OFFSET = 0x670000
FALLBACK_FS_SIZE = 0x180000

# Partition table: data partitions with these subtypes hold SPIFFS/LittleFS.
# Arduino's LittleFS uses the "spiffs" subtype (0x82); newer IDF has 0x83.
DATA_TYPE = 0x01
FS_SUBTYPES = (0x82, 0x83)

KNOWN_VIDS = {
    0x303A: "Espressif native USB (XIAO ESP32S3)",
    0x10C4: "CP210x",
    0x1A86: "CH340/CH9102",
    0x0403: "FTDI",
}

# import name -> pip name
REQUIRED = {"esptool": "esptool", "serial": "pyserial", "littlefs": "littlefs-python"}


def ensure_packages():
    """Make sure esptool, pyserial and littlefs-python can be imported."""
    missing = []
    for mod, pip_name in REQUIRED.items():
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(pip_name)
    if not missing:
        return

    print("Missing Python packages: " + ", ".join(missing))
    try:
        answer = input("Install them now with pip? [Y/n] ").strip().lower()
    except EOFError:
        answer = "n"
    if answer not in ("", "y", "yes"):
        sys.exit("Install them yourself with:  python -m pip install " + " ".join(missing))
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", *missing])
    importlib.invalidate_caches()


def pick_port():
    """Find the board's serial port; ask the user if there is more than one candidate."""
    from serial.tools import list_ports

    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    if not ports:
        sys.exit(
            "No serial ports found. Plug the XIAO in with a data-capable USB-C cable.\n"
            "If it is not detected: hold the BOOT button, plug in USB, then release BOOT."
        )

    likely = [p for p in ports if p.vid in KNOWN_VIDS]
    candidates = likely or ports

    if len(candidates) == 1:
        p = candidates[0]
        print(f"Using {p.device} ({p.description})")
        return p.device

    print("Several serial ports found:")
    for i, p in enumerate(candidates, 1):
        print(f"  {i}) {p.device} - {p.description}")
    while True:
        choice = input("Choose a port number: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(candidates):
            return candidates[int(choice) - 1].device


def ask_for_file():
    """Let the user choose the .bin file (dialog if possible, typed path otherwise)."""
    path = ""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="Select the application .bin file",
            filetypes=[("Firmware", "*.bin"), ("All files", "*.*")],
        )
        root.destroy()
    except Exception:
        path = input("Path to the .bin file: ").strip().strip('"')
    if not path:
        sys.exit("No file selected.")
    return path


def run(cmd):
    print("\n> " + " ".join(cmd) + "\n")
    return subprocess.call(cmd)


def esptool_cmd(name):
    """esptool v5+ uses hyphenated commands (write-flash); older versions use write_flash."""
    import esptool

    try:
        major = int(str(esptool.__version__).split(".")[0])
    except (AttributeError, ValueError):
        major = 5
    return name.replace("_", "-") if major >= 5 else name


def find_fs_partition(base, workdir):
    """Read the partition table from the board; return (offset, size) of the FS partition."""
    dump = Path(workdir) / "partitions.bin"
    print("Reading partition table from the board...")
    if run(base + [esptool_cmd("read_flash"), hex(PT_OFFSET), hex(PT_SIZE), str(dump)]) != 0 or not dump.is_file():
        return None

    data = dump.read_bytes()
    for i in range(0, len(data) - 31, 32):
        entry = data[i:i + 32]
        if entry[:2] != b"\xAA\x50":  # end of table (0xFFFF) or MD5 record (0xEBEB)
            if entry[:2] in (b"\xFF\xFF", b"\xEB\xEB"):
                break
            continue
        p_type, p_sub = entry[2], entry[3]
        offset, size = struct.unpack("<II", entry[4:12])
        label = entry[12:28].split(b"\0")[0].decode("ascii", "replace")
        if p_type == DATA_TYPE and p_sub in FS_SUBTYPES:
            print(f"Found filesystem partition '{label}': offset {hex(offset)}, size {hex(size)}")
            return offset, size
    return None


def build_littlefs_image(config_path, fs_size, out_path):
    """Create a LittleFS image of fs_size bytes holding /config.txt."""
    from littlefs import LittleFS

    if fs_size % FS_BLOCK:
        sys.exit(f"Filesystem size {hex(fs_size)} is not a multiple of {FS_BLOCK}.")

    fs = LittleFS(block_size=FS_BLOCK, block_count=fs_size // FS_BLOCK,
                  read_size=256, prog_size=256)
    content = Path(config_path).read_bytes()
    with fs.open("config.txt", "wb") as f:
        f.write(content)

    image = bytes(fs.context.buffer)
    Path(out_path).write_bytes(image)
    print(f"Built LittleFS image: {len(image):,} bytes, /config.txt = {len(content):,} bytes")


def main():
    parser = argparse.ArgumentParser(
        description="Flash app .bin and a LittleFS image with config.txt to a XIAO ESP32S3.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("file", nargs="?", help="Application .bin (dialog opens if omitted, unless --fs-only)")
    parser.add_argument("--config", "-c", default="config.txt",
                        help="File stored as /config.txt on LittleFS (default: ./config.txt)")
    parser.add_argument("--port", "-p", help="Serial port, e.g. COM5 (auto-detected if omitted)")
    parser.add_argument("--baud", type=int, default=460800, help="Flash baud rate (default: 460800)")
    parser.add_argument("--app-only", action="store_true", help="Flash only the application")
    parser.add_argument("--fs-only", action="store_true", help="Flash only the LittleFS image (config.txt)")
    parser.add_argument("--fs-offset", type=lambda x: int(x, 0),
                        help="Override FS partition offset, e.g. 0x670000")
    parser.add_argument("--fs-size", type=lambda x: int(x, 0),
                        help="Override FS partition size, e.g. 0x180000")
    args = parser.parse_args()

    if args.app_only and args.fs_only:
        sys.exit("Use only one of --app-only / --fs-only.")
    do_app = not args.fs_only
    do_fs = not args.app_only

    firmware = None
    if do_app:
        firmware = Path(args.file or ask_for_file()).expanduser()
        if not firmware.is_file():
            sys.exit(f"File not found: {firmware}")
        if "merged" in firmware.name.lower():
            sys.exit(
                f"'{firmware.name}' looks like a merged image (bootloader + partitions + app).\n"
                f"This script writes the app only, at {hex(APP_OFFSET)}. Use the plain app .bin instead."
            )

    config = Path(args.config).expanduser()
    if do_fs and not config.is_file():
        sys.exit(f"Config file not found: {config}\nCreate it or pass --config <file>.")

    ensure_packages()
    port = args.port or pick_port()
    base = [sys.executable, "-m", "esptool", "--chip", CHIP, "--port", port, "--baud", str(args.baud)]

    write_args = []

    with tempfile.TemporaryDirectory() as tmp:
        if do_fs:
            if args.fs_offset is not None and args.fs_size is not None:
                fs_offset, fs_size = args.fs_offset, args.fs_size
                print(f"Using given FS partition: offset {hex(fs_offset)}, size {hex(fs_size)}")
            else:
                found = find_fs_partition(base, tmp)
                if found:
                    fs_offset, fs_size = found
                else:
                    fs_offset, fs_size = FALLBACK_FS_OFFSET, FALLBACK_FS_SIZE
                    print(f"WARNING: no FS partition found, assuming default_8MB layout "
                          f"({hex(fs_offset)}, {hex(fs_size)}).")
            fs_image = Path(tmp) / "littlefs.bin"
            build_littlefs_image(config, fs_size, fs_image)
            write_args += [hex(fs_offset), str(fs_image)]

        if do_app:
            print(f"\nApp: {firmware.name} ({firmware.stat().st_size:,} bytes) at {hex(APP_OFFSET)}")
            write_args = [hex(APP_OFFSET), str(firmware)] + write_args

        # One write_flash call = one connection and one reset at the end
        if run(base + [esptool_cmd("write_flash")] + write_args) != 0:
            return fail()

    print("\nDone. If the board does not restart by itself, press the RESET (R) button.")
    return 0


def fail():
    print(
        "\nFlashing failed. Things to try:\n"
        "  - Hold BOOT (B), tap RESET (R), release BOOT, then run the script again\n"
        "    (or hold BOOT while plugging in USB)\n"
        "  - After a reset the COM port can change on native USB; check the port number\n"
        "  - Use a data-capable USB-C cable and close Serial Monitor / other programs using the port\n"
        "  - Lower the speed:  --baud 115200"
    )
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
