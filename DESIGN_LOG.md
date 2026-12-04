# Design log

## 2026-12-04 · Recover interrupted imports and assembly

The [source bin](authored_pack/binmode.py) records original paths and content hashes before moving files. On restart it checks the recorded process, paths and file hashes before restoring staged inputs. [Pack assembly](authored_pack/pack.py) verifies the surviving backup before restoring an interrupted replacement. Ambiguous recovery stops for operator inspection. The [state transition tests](tests/test_state_transitions.py) exercise these paths with disposable files.

The [demo](scripts/demo_v1.sh) consumes the path returned by assembly so it also works when the output location changes. The [receiver examples](README.md#verify-a-received-zip) use the public CLI error contract. [Release tests](tests/test_public_release_contract.py) run them against a valid ZIP and an altered copy.
