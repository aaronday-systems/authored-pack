# Authored Pack v0.2.7

The terminal interface keeps staged inputs when you cancel assembly. It waits for active imports before quitting and picks up changes made to a file in the watch folder. On the Sources screen, press `P` to paste or drag a path.

If `consume-bin` was interrupted after moving files, its next run uses its recovery journal to check and restore staged originals before selecting more files. If a destination is occupied or the saved bytes have changed, it stops for inspection. Assembly can also restore a verified backup left by an interrupted pack replacement.

The demo verifies and inspects the ZIP returned by assembly. The README includes three receiver commands that are exercised against both valid and damaged ZIPs. On damaged payloads, `verify` and both JSON inspection commands return a failure status.
