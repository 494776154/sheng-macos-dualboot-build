#!/usr/bin/env python3
"""Compile and link the Wi-Fi interfaces that failed in the macOS build."""

from pathlib import Path
import subprocess
import sys
import tempfile


device = Path(sys.argv[1])
wifi = device / "drivers/Ath12kWifi"
driver = (wifi / "src/nw_wifi.c").read_text()
awdl = (device / "package/WifiAwdl.cpp").read_text()
bluetooth = (device / "package/BluetoothProbe.cpp").read_text()
coex = awdl[awdl.index("void onAwdlBtCoexChanged("):awdl.index("void onAwdlActionRx(")]
setter = bluetooth[bluetooth.index("static uint32_t awdlCoexActive;"):]
setter = setter[:setter.index("\n}") + 2]

# Compile the actual fallback against the actual driver ABI. The rest of the
# board's macOS glue needs the XNU headers and is built by the macOS job.
getter = driver[driver.index("static uint32_t nw_country_cache;"):
                driver.index("static void sync_awdl_country(void)")]
fallback = awdl[awdl.index("void opsCountryGet("):
                awdl.index("void opsSleepQuiesce(")]
event_start = awdl.index("const struct nw_wifi_awdl_events kAwdlDriverEvents")
events = awdl[event_start:awdl.index("\n};", event_start) + 3]

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)
    driver_source = path / "country.c"
    driver_source.write_text('#include "nw_abi.h"\n' + getter + """
void seed_country(uint32_t country) {
  nw_country_cache = country;
}
""")
    board_source = path / "consumer.cpp"
    board_source.write_text('#include "nw_abi.h"\n#include <cstring>\n' + fallback + """
extern "C" void seed_country(uint32_t country);
extern "C" int nw_wifi_bss_count() { return 0; }
extern "C" int nw_wifi_bss_get(int, nw_bss_info *) { return -1; }

int main() {
  nw_board board{};
  board.pci_mrrs = 512;
  char cc[3];
  opsCountryGet(nullptr, cc);
  if (std::strcmp(cc, "XX") != 0) return 1;
  seed_country(('C' << 8) | 'N');
  opsCountryGet(nullptr, cc);
  return std::strcmp(cc, "CN") != 0 || board.pci_mrrs != 512;
}
""")
    flags = ["-Wall", "-Wextra", "-Werror", "-I", str(wifi / "include")]
    obj = path / "country.o"
    exe = path / "wifi-abi"
    subprocess.run(["cc", "-std=c11", *flags, "-c", driver_source, "-o", obj], check=True)
    subprocess.run(["c++", "-std=c++17", *flags, board_source, obj, "-o", exe], check=True)
    subprocess.run([exe], check=True)

    if sys.platform == "darwin":
        events_source = path / "events.cpp"
        events_source.write_text("""#include "nw_abi.h"
void onAwdlRx(const uint8_t *, size_t) {}
void onAwdlStateChanged(const nw_wifi_awdl_status *) {}
void onAwdlActionRx(const nw_wifi_awdl_action_meta *, const uint8_t *, size_t) {}
extern "C" void sheng_bt_set_awdl_coex(int) __attribute__((weak_import));
""" + coex + events + """
extern "C" const nw_wifi_awdl_events *entry() { return &kAwdlDriverEvents; }
""")
        obj = path / "events.o"
        subprocess.run(["xcrun", "--sdk", "iphoneos", "clang++",
                        "-target", "arm64e-apple-ios27.0", "-mkernel", "-std=c++17",
                        *flags, "-c", events_source, "-o", obj], check=True)
        bt_source = path / "bluetooth.cpp"
        bt_source.write_text('#include "qbt.h"\n' + setter)
        bt_obj = path / "bluetooth.o"
        subprocess.run(["xcrun", "--sdk", "iphoneos", "clang++",
                        "-target", "arm64e-apple-ios27.0", "-mkernel", "-std=c++17",
                        *flags, "-I", device / "drivers/QcaBluetooth/include",
                        "-c", bt_source, "-o", bt_obj], check=True)
        subprocess.run(["xcrun", "ld", "-static", "-arch", "arm64e",
                        "-platform_version", "ios", "27.0", "27.0", "-e", "_entry",
                        "-o", path / "awdl-arm64e", obj, bt_obj], check=True)
        print("PASS: ARM64e link of sheng's AWDL event table")

print("PASS: sheng PCI MRRS member and AWDL country fallback compile, link and run")
