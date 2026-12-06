#!/usr/bin/env bash
set -euo pipefail
. "$AIO_REPO/scripts/lib.sh"
SDK="${AIO_ANDROID_SDK:-$AIO_TOOLS/android-sdk}"; FL="${AIO_FLUTTER:-$AIO_TOOLS/flutter}"
# JDK: reuse an installed JDK >= 17; otherwise install JDK 17
JH=""; JMAJ=0
if have javac; then JMAJ=$(javac -version 2>&1 | sed -E 's/javac ([0-9]+).*/\1/'); JH=$(dirname "$(dirname "$(readlink -f "$(command -v javac)")")"); fi
if [ "${JMAJ:-0}" -lt 17 ] 2>/dev/null; then
  JH=""
  if [ "$OS" = Linux ] && have apt-get; then $SUDO apt-get install -y -qq openjdk-17-jdk-headless 2>/dev/null || true; [ -d /usr/lib/jvm/java-17-openjdk-amd64 ] && JH=/usr/lib/jvm/java-17-openjdk-amd64; fi
  if [ -z "$JH" ] && [ "$OS" = Darwin ]; then brew install openjdk@17 >/dev/null 2>&1 || true; JH=$(/usr/libexec/java_home -v 17 2>/dev/null || true); fi
  if [ -z "$JH" ]; then
    case "$ARCH" in x86_64) A=x64;; arm64|aarch64) A=aarch64;; *) A=x64;; esac; [ "$OS" = Darwin ] && P=mac || P=linux
    mkdir -p "$AIO_TOOLS/jdk17" && curl -fsSL "https://api.adoptium.net/v3/binary/latest/17/ga/$P/$A/jdk/hotspot/normal/eclipse" | tar xz -C "$AIO_TOOLS/jdk17" --strip-components=1 && JH="$AIO_TOOLS/jdk17"
    [ "$OS" = Darwin ] && JH="$JH/Contents/Home"
  fi
fi
[ -n "$JH" ] && export JAVA_HOME="$JH" PATH="$JH/bin:$PATH"
if [ ! -x "$FL/bin/flutter" ]; then mkdir -p "$(dirname "$FL")"; git clone --depth 1 -b stable https://github.com/flutter/flutter.git "$FL"; fi
if [ ! -x "$SDK/cmdline-tools/latest/bin/sdkmanager" ]; then
  mkdir -p "$SDK/cmdline-tools"; [ "$OS" = Darwin ] && P=mac || P=linux
  CT=$(curl -fsSL https://developer.android.com/studio | grep -o "commandlinetools-$P-[0-9]*_latest.zip" | head -1); CT=${CT:-commandlinetools-$P-13114758_latest.zip}
  curl -fsSL -o /tmp/ct.zip "https://dl.google.com/android/repository/$CT" && unzip -q -o /tmp/ct.zip -d "$SDK/cmdline-tools" && rm -rf "$SDK/cmdline-tools/latest" && mv "$SDK/cmdline-tools/cmdline-tools" "$SDK/cmdline-tools/latest" && rm /tmp/ct.zip
fi
export ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK"
yes | "$SDK/cmdline-tools/latest/bin/sdkmanager" --licenses >/dev/null 2>&1 || true
if [ ! -d "$SDK/platform-tools" ] || [ -z "$(ls "$SDK/build-tools" 2>/dev/null)" ] || [ -z "$(ls "$SDK/platforms" 2>/dev/null)" ]; then
  "$SDK/cmdline-tools/latest/bin/sdkmanager" "platform-tools" "platforms;android-35" "build-tools;35.0.0" "ndk;28.2.13676358" >/dev/null 2>&1 || warn "sdkmanager step failed - run it manually"
else echo "Android SDK already present at $SDK - reusing"; fi
J="$AIO_TOOLS/android-jars"; mkdir -p "$J"
[ -n "$(ls "$J"/APKEditor-*.jar 2>/dev/null)" ] || { V=$(gh_latest REAndroid/APKEditor); curl -fsSL -o "$J/APKEditor-${V#V}.jar" "https://github.com/REAndroid/APKEditor/releases/download/$V/APKEditor-${V#V}.jar"; }
[ -n "$(ls "$J"/bundletool-all-*.jar 2>/dev/null)" ] || { V=$(gh_latest google/bundletool); curl -fsSL -o "$J/bundletool-all-$V.jar" "https://github.com/google/bundletool/releases/download/$V/bundletool-all-$V.jar"; }
for t in smali baksmali; do [ -n "$(ls "$J"/$t-*.jar 2>/dev/null)" ] || curl -fsSL -o "$J/$t-2.5.2.jar" "https://bitbucket.org/JesusFreke/smali/downloads/$t-2.5.2.jar"; done
env_set AIO_ANDROID_SDK "$SDK"; env_set AIO_FLUTTER "$FL"; env_set AIO_JARS "$J"; [ -n "$JH" ] && env_set AIO_JAVA_HOME "$JH"
install_bins "$AIO_REPO/modules/android-apk"
"$AIO_HOME/bin/aio-keystore" >/dev/null || true   # debug keystore lives in $AIO_HOME/keystores (never in the repo)
