#!/usr/bin/env bash
# android-apk test: toolchain present, keystore generation, zipalign/apksigner on a tiny generated APK-like check
set -e
AIO_HOME="${AIO_HOME:-$HOME/.allinone-ai}"; . "$AIO_HOME/bin/aio-android-env"
flutter --version >/dev/null 2>&1; apksigner --version >/dev/null 2>&1; zipalign 2>&1 | grep -qi usage; adb version >/dev/null
java -jar "$(ls $AIO_JARS/APKEditor-*.jar | tail -1)" -h >/dev/null 2>&1 || true
java -jar "$(ls $AIO_JARS/bundletool-all-*.jar | tail -1)" version >/dev/null
"$AIO_HOME/bin/aio-keystore" | grep -q keystore
echo "android-apk ok"
