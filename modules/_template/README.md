# Module template

A module is a folder `modules/<name>/` (built-in) or `modules/user/<name>/` (generated) with:

| File | Purpose |
|---|---|
| `module.json` | manifest: `name`, `description`, `version`, `depends` (other modules), `apt`/`brew` packages, `install`, `skills`, `commands`, `test`, `use_when` (one line for the router), optional `heavy`/`default`/`options` |
| `install.sh` | runs with `AIO_REPO AIO_HOME AIO_TOOLS AIO_OUT OS ARCH SUDO` set; source `scripts/lib.sh`; call `install_bins` to publish `bin/*` |
| `bin/` | the commands the skills call |
| `skills/<skill>/SKILL.md` | OpenClaw skill (frontmatter `name`, `description`, then short usage instructions - keep it tiny, CPU prompts are slow) |
| `test.sh` | exits 0 when the module works |

Create one from a working script: `aio new-module my-tool --script ./my_tool.py --description "..." --use-when "..." --usage "Run `my-tool FILE` ..."`.
It scaffolds from the `*.tmpl` files here, tests it, and registers it only if the test passes. The brain (OpenClaw) learns it via the regenerated router.
