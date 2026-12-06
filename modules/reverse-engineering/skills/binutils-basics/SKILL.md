---
name: binutils-basics
description: Quick file triage with file, strings, xxd and objdump.
---
- Type: `file FILE`
- Strings: `strings -n 8 FILE | head -100`
- Hex: `xxd FILE | head -40`
- Disassemble ELF: `objdump -d FILE | head -200`; headers `objdump -x FILE | head -80`; symbols `objdump -T FILE`.
- APK/ZIP list: `unzip -l FILE.apk`.
