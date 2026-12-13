# Building a website with the Tools agent (v2.9.1)

The **Tools** agent can write real files into the sandbox workspace folder (`data/workspace`, shown in Settings) and run checks on them.
Pick **tools** in the launcher's engine pills (not Auto) and open the **👁 Watch** panel to see every step: the plan, each file written
(with a preview of the code), the syntax check, and any fix.

## What v2.9.1 changed for this
- A long `write_file` reply that is **cut off** (token limit), has raw newlines/bad escapes, or is wrapped in prose/fences is now **recovered**
  instead of being returned as plain text: the part that was written is saved and the model is asked to continue with the new
  `append_file` tool. Config: `engines.tools.max_tokens` (default 1200; use 4000-6000 for big files) and `engines.tools.max_steps` (default 6; use 12-14 for a site).
- **Syntax check after every write**: JavaScript (needs node), JSON and Python files are checked and the model is told which file is broken, so it fixes
  that file instead of guessing.
- **Double-escaped files** (the whole file on one line full of literal `\n`) are decoded automatically.
- Watch shows a code preview for each file written.

## Suggested settings for a CPU-only machine (tested: 8 CPUs, 16 GB, no GPU)
```
aio-hub config engines.tools.local_model qwen2.5-coder:7b
aio-hub config engines.tools.max_steps 14
aio-hub config engines.tools.max_tokens 6000
aio-hub config local.num_ctx 16384
```
Qwen2.5-Coder 7B Q4 generates about 5-9 tokens/s on 8 CPU cores; a 5-file shop takes roughly 12-15 minutes.

## Prompt that works (minimal e-commerce site)
Use five small files, spell out the function names, and tell the model which file owns what. See `docs/prompts/ecommerce-site.txt`.

## Honest limits
A 7B model on CPU needs a very specific prompt and sometimes makes small mistakes (e.g. repeating a variable, wrong file). The syntax check
catches the broken ones; visual/behaviour bugs still need a human look or a Playwright check.
