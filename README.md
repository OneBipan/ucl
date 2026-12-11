# ucl

Development and test harness for a short-video editing engine.

The engine source and its test fixtures are kept in an encrypted bundle (`private.tar.gz.enc`).
Workflows decrypt it with a repository secret, run tests and benchmark renders, and upload results only as
encrypted, short-lived artifacts. Nothing is published from this repository.

Files: `private.tar.gz.enc` (engine at its tagged commit, see `engine/ci/ENGINE_COMMIT`), `engine_history.bundle.enc`
(full engine git history as a git bundle: branches dev-r6, master, ucl-r1 and tags), `reference.enc` (approved
benchmark clip for the reference check). Same key for all three.
