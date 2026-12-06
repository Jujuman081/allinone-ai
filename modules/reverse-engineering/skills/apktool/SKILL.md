---
name: apktool
description: Decode/rebuild Android APK resources and AndroidManifest.xml with apktool (CLI).
---
- Decode: `apktool d -f -o ~/allinone-output/NAME FILE.apk` (add `-s` to skip smali for speed)
- Manifest: `~/allinone-output/NAME/AndroidManifest.xml`; strings in `res/values/strings.xml`.
- Rebuild: `apktool b DIR -o out.apk` (unsigned).
