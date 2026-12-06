---
name: apk-modify
description: Open, modify, rebuild, align and sign an APK you own (apktool, smali/baksmali, zipalign, apksigner).
---
- Rename app + re-sign in one step: `aio-apk-modify IN.apk --label "New Name" [--package new.id] [-o OUT.apk]`
- Manual: `apktool d -o DIR IN.apk` ; edit DIR (AndroidManifest.xml, res/, smali/) ; `apktool b -o out.apk DIR` ; `aio-apk-sign out.apk`
- smali: `aio-baksmali d classes.dex -o smali_out` / `aio-smali a smali_out -o classes.dex`
- Verify: `apksigner verify --verbose out-signed.apk` (the sign script already does it).
- Only modify apps the owner owns or is permitted to modify.
