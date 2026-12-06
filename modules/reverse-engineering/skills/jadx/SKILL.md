---
name: jadx
description: Decompile an Android APK/DEX/JAR to Java with jadx. Use for "decompile this apk", package name, activities.
---
Quickest answer (package, launcher, activities, permissions, hosts): run `aio-api-map FILE.apk` with exec and read the printed report.
Raw decompile: `jadx -d ~/allinone-output/NAME --threads-count 2 FILE.apk` (errors are normal).
Output layout: sources in `NAME/sources/`, manifest at `NAME/resources/AndroidManifest.xml` (NOT at the top level).
Manifest facts: `grep -o 'package="[^"]*"' NAME/resources/AndroidManifest.xml`; `grep -o '<activity[^>]*android:name="[^"]*"' NAME/resources/AndroidManifest.xml`.
