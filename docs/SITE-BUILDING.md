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

## Test result (v2.9.1, 2026-12-13): e-commerce shop built by Qwen2.5-Coder 7B on 8 CPUs, no GPU
- Build from one prompt (docs/prompts/ecommerce-site.txt, tools engine): 5 files written, all JS passes `node --check`, 12.8 minutes. A Playwright run over it (nav links, product list, detail, cart, checkout, mobile, keyboard, console) passed **8 of 12** checks.
- Bugs in the AI's output: the router built function names with `eval` from the lowercased URL hash (cart/checkout/products pages broke), product pictures were emoji used as `<img src>` (404s), product cards had no detail links.
- A second, more detailed "fix" prompt split the pages into views-shop.js / views-cart.js / app.js. The views were correct, but the model then wrote a router that rendered every page at once. With only that router replaced by hand, **20 of 25** checks passed (nav, 8 products with detail links, add to cart and badge, checkout validation, TEST payment, success page, cart cleared, mobile, keyboard). Still failing: the cart page threw `toFixed` of undefined, so +/-/Remove and the cart total could not be checked.
- Conclusion: a 7B model on CPU gets the structure and most of the code right but needs a human (or a bigger model) for the glue code. Use the prompt, review in Watch, and ask for one targeted fix per file.
- Also seen: the 7B model sometimes misuses `append_file` (re-appending an old version after a stub). Tell it "never use append_file" when you ask for a full rewrite.

## v2.9.2: automatic self-check
After the Tools agent finishes a website, AIO Hub now checks it by itself (headless browser: page load, nav routes, product page, add to cart, cart) and, if it finds errors, gives them to the model for one fix round. Watch shows the web_check results.

## Final shop (2026-12-13)
- Raw AI output: kept unchanged in the workspace folder data/workspace/shop.
- Final version, labelled "AI-built, router+cart glue fixed by hand": served at http://127.0.0.1:8096/shop-final/ on the test box. Hand fixes: the router in app.js (the AI router rendered every page at once), the cart page in views-cart.js (cart items store only id and qty, but the AI read item.name / item.price, so money(undefined) threw "toFixed of undefined"; Remove only lowered the quantity), plus styling for the card/grid/hero classes. Result: 26 of 26 Playwright checks pass, zero console errors.
