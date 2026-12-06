---
name: package-skill
description: Save a working script or tool you built as a new reusable module (manifest + skill + test), registered for future use.
---
When a script you wrote works and is reusable:
1. Put it in a file (e.g. ~/allinone-output/tools/NAME.py or .sh) with a shebang line and a clear `--help`.
2. Run: `aio new-module NAME --script PATH --description "what it does" --use-when "when to use it" --usage "Run `NAME ARGS` ... (what it prints)"`
   Optional: `--test-cmd 'NAME --selftest'` (a command that exits 0 if it works), `--depends other-module`.
3. It is scaffolded under modules/user/NAME/, tested, and registered ONLY if the test passes. If the test fails, fix the script and re-run (use a new name or delete the draft folder).
4. Tell the owner the module name and how to call it. Then `aio-memory add "module NAME: what it does" --tag module`.
Names: lowercase letters, digits, dashes. Never package anything containing secrets.
