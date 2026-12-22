**Why isn't the internet working?** Diagnose finds out, one well-chosen test at a time. It only looks: it never changes a setting, and nothing is uploaded.

| Your computer | Download |
|---|---|
| Windows 10 or 11 | `Diagnose-Windows.exe` |
| Mac with an M1 chip or newer | `Diagnose-Mac-AppleSilicon.dmg` |
| Older Mac with an Intel chip | `Diagnose-Mac-Intel.dmg` |
| Linux, or any system with Python | `diagnose_net-*.whl` (see the README) |

**New in 0.1.1:** faster on a Mac. Reading the Wi-Fi signal is slow there, so Diagnose now skips it when quicker tests settle the answer. A healthy MacBook that took 8.7 seconds should now take about 4.

**The first time you open it,** your system warns that it doesn't know the developer. The apps aren't signed with a paid developer certificate. The source code is in this repository, and these files are built from it by GitHub.

- **Windows:** double-click the file. If "Windows protected your PC" appears, choose **More info**, then **Run anyway**.
- **Mac:** open the `.dmg` and drag Diagnose to Applications, then open it. If macOS blocks it, go to **System Settings > Privacy & Security**, scroll down and choose **Open Anyway**.

On a work computer, ask your IT team first.
