---
name: adb-debug
description: Debug Android apps with adb - devices, install, logcat, crashes, screenshots. Emulator optional.
---
- `aio-adb devices` | `aio-adb install app.apk` | `aio-adb log com.pkg.name` | `aio-adb crash` | `aio-adb shot out.png`
- No device? An emulator is optional: create an AVD with avdmanager and run it headless (`emulator -avd NAME -no-window -no-audio`); it needs lots of RAM, so unload the LLM first.
