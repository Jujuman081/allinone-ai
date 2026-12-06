---
name: apk-bundles
description: Merge/split app bundles - .apks/.xapk/.apkm to one APK (APKEditor), and .aab to .apks (bundletool).
---
- Merge splits to one APK: `aio-apkeditor m -i app.apks -o merged.apk` (works for .apks .xapk .apkm or a folder of splits), then `aio-apk-sign merged.apk`.
- AAB to APKs: `aio-bundletool build-apks --bundle=app.aab --output=app.apks --mode=universal` (unzip the universal.apk from the .apks).
- Inspect: `unzip -l FILE`.
