# Archived chat evaluation harness

This directory is a byte-preserving archive of the evaluation code, tests, datasets,
judge definitions, coupled root scripts, and selected experiment evidence that lived in
`relationship-quest-chat` at commit
`2022dbcebf6061b102a608196f6c105a31da0731`.

It is reference and reproduction material. It is outside `eval-svc/src`, package discovery,
the test collection path, and the evaluation image. Nothing in this directory is an active
CLI or supported import surface.

`MANIFEST.tsv` records the source commit, original chat-relative path, and SHA-256 digest for
all 356 archived source files. The manifest intentionally excludes this README and itself.

Historical scripts in this archive import chat internals and assume the old repository
layout. Reproduction therefore requires a separate checkout of the exact source commit and
the historical environment described by the archived files. Do not add this directory to
`PYTHONPATH`, install its nested package, or copy its compiler into the maintained evaluation
service.

The maintained command surface and the disposition of the old commands are documented in
`../../MIGRATION.md`.
