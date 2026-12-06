---
name: android-build
description: Build Android APKs from a Flutter project (Flutter + Android SDK + JDK). Create, build, and locate release APKs.
---
- Build: `aio-flutter-build PROJECT_DIR release` (frees RAM first; takes minutes). APK: PROJECT_DIR/build/app/outputs/flutter-apk/app-release.apk
- New app: `. ~/.allinone-ai/bin/aio-android-env; flutter create --org com.example --project-name myapp ~/allinone-output/myapp`
- Sign for install: `aio-apk-sign app-release.apk` (debug key). Release signing needs the owner's own keystore (AIO_KS_PASS/AIO_KS_ALIAS in env).
