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

# Compile the actual fallback against the actual driver ABI. The rest of the
# board's macOS glue needs the XNU headers and is built by the macOS job.
getter = driver[driver.index("static uint32_t nw_country_cache;"):
                driver.index("static void sync_awdl_country(void)")]
fallback = awdl[awdl.index("void opsCountryGet("):
                awdl.index("void opsSleepQuiesce(")]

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

print("PASS: sheng PCI MRRS member and AWDL country fallback compile, link and run")
