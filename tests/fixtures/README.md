# Parser fixtures

Recorded command output used by the parser tests. Each OS folder holds normal, edge and broken cases.

## Where they came from

| Folder | Provenance |
|---|---|
| `linux/` | Files named `*_container.*` and `ping_ok_loopback.txt` were captured from real commands in the development container. The others were captured in the Fault Lab or written to match iproute2, iputils, BusyBox, iw and nmcli output exactly, field for field. |
| `windows/` | **Reconstructed**, not captured. Diagnose was developed on Linux. These files follow the documented output formats of `ipconfig /all`, `route print`, `ping`, `netsh wlan`, `reg query`, `tracert` and PowerShell `ConvertTo-Json`, including the English, German, French and Japanese wording. |
| `macos/` | **Reconstructed**, not captured, for the same reason: `ifconfig`, `route get`, `networksetup`, `system_profiler -json` and `scutil`. |

CI runs every probe on real Windows Server and macOS runners as well (`scripts/check_report.py`), which covers the main path but not Wi-Fi, other display languages or the text fallbacks. Reconstructed fixtures carry the risk that a real machine prints something slightly different. To replace them with real captures, run this on the machine and copy the files in:

```bash
diagnose capture-fixtures --out captured/
```

It runs the same read-only commands the probes use and writes their raw output, with addresses and names redacted. Nothing is sent anywhere.

## Cases worth knowing

- `windows/ping_unreachable_en.txt`: Windows counts "Destination host unreachable" replies from the local machine as *received*. The summary says 0% loss when nothing actually came back. The parser only counts lines with `TTL=`.
- `windows/ps_snapshot_single_objects_ps7.json`: `ConvertTo-Json` writes a single object instead of a one-element array, and PowerShell 7 writes enum names (`"Dhcp"`) where Windows PowerShell 5.1 writes numbers (`3`).
- `windows/ps_snapshot_apipa_bom.json`: output starting with a UTF-8 byte-order mark and `null` for the routes list.
- `windows/netsh_wlan_location_denied.txt`: Windows 11 24H2 refuses to show Wi-Fi details without Location permission. The result must be `inconclusive`, not "no Wi-Fi".
- `windows/route_print_de_vpn.txt`: a VPN's on-link default route ("Auf Verbindung") alongside the real gateway.
- `linux/proc_net_wireless_unsigned.txt`: drivers that report signal level as an unsigned byte (195 means −61 dBm).
- `linux/ping_duplicates.txt`: duplicate replies must not count as extra received packets.
- `macos/airport_connected.json`: macOS 14.4+ shows the SSID as `<redacted>` without Location permission, but the signal is still there.
