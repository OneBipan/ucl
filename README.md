# ucl

Development and test harness for a short-video editing engine.

The engine source is kept as an encrypted git history: `engine_history.bundle.enc` (base) plus small encrypted
increments in `engine_inc/` (applied in order). `ENGINE_REF` names the engine tag to build and `ENGINE_TREE` its expected
git tree; `.github/engine.sh` rebuilds and checks it. `reference.enc` is the approved benchmark clip. Workflows decrypt
with a repository secret and upload results only as encrypted, short-lived artifacts. Nothing is published from this
repository.
