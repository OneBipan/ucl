# ucl

Development and test harness for a short-video editing engine.

The engine source and its test fixtures are kept in an encrypted bundle (`private.tar.gz.enc`).
Workflows decrypt it with a repository secret, run tests and benchmark renders, and upload results only as
encrypted, short-lived artifacts. Nothing is published from this repository.
