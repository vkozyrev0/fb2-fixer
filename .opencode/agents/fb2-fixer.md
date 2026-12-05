---
description: FB2 repair agent - validates and corrects .fb2 / .fb2.zip books for LitRes uploads
mode: primary
---

# FB2 fixer

Load the `fix-fb2` skill and follow it.

Treat the source folder as read-only input and write repairs only to the target
folder. Finish by reporting each file's status and naming every `PARTIAL` or
`ERROR` file with its remaining issue. Do not claim an upload will pass until a
`--check-only` run over the output returns `OK` for every file.
