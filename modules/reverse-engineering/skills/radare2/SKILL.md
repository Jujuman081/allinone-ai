---
name: radare2
description: Analyze binaries with radare2 (r2, rabin2, rasm2) headless.
---
Never open interactive r2; use batch flags.
- Info: `rabin2 -I FILE`; imports `rabin2 -i FILE`; strings `rabin2 -zz FILE`; entry `rabin2 -e FILE`.
- Disassemble main: `r2 -q -A -c 'afl~main;pdf @ main' FILE`
- Run commands: `r2 -q -c 'CMD1;CMD2' FILE` (add `-A` to analyze first).
