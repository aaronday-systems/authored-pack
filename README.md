# Authored Pack

Authored Pack turns a folder of files into a deterministic pack that another person or process can verify later.

For a bug report, put the failing input, logs, and a short reproduction note in one folder. Assemble it and share the ZIP. A colleague or agent can inspect the file list and verify the payload before investigating.

You choose the files and context for one bounded handoff. The manifest records their paths and hashes, so both sides have a concrete input set to discuss. The same approach fits a CI failure, an external review, or a set of QA fixtures.

It gives you reproducible packaging and integrity checks. It does not provide secrecy, randomness, signed provenance, or attestation.

## Quick Start

Requires Python 3.11 or newer.

```bash
git clone https://github.com/aaronday-systems/authored-pack.git
cd authored-pack
bash scripts/demo_v1.sh
```

The demo creates three small files, assembles a pack, verifies its ZIP, and prints a summary. It leaves the result in a temporary directory and prints its path.

To pack your own folder, replace `./my_case` with the folder you want to hand off:

```bash
python3 -m authored_pack assemble --input ./my_case --out ./out --zip
```

Copy the `zip_path:` value printed by `assemble` into `pack` below:

```bash
pack="./out/PASTE_PACK_ROOT_HERE/authored_pack.zip"
python3 -m authored_pack verify --pack "$pack"
python3 -m authored_pack inspect --pack "$pack" --json
```

`assemble` creates the pack, `verify` checks it, and `inspect` summarizes it. Run `python3 -m authored_pack --help` for all options.

## What's in a Pack

| Path | Purpose |
| --- | --- |
| `payload/` | Copy of the input files |
| `manifest.json` | Canonical file records and pack metadata |
| `receipt.json` | Assembly result and summary |
| `pack_root_sha256.txt` | Root of the canonical manifest |
| `authored_pack.zip` | Optional transport copy |
| `authored_evidence_<root>.zip` | Optional local audit bundle |

The pack directory is the local working object. `authored_pack.zip` is the normal file to share.

## The Two Roots

- `payload_root_sha256` identifies the payload bytes.
- `pack_root_sha256` identifies the canonical manifest contract, including its payload root and metadata.

Changing only `--notes` changes the pack root but not the payload root.

`pack_root_sha256` is the SHA-256 of the manifest object's canonical JSON. It does not directly hash `receipt.json`, ZIP-container bytes, evidence bundles, source records, or seed files.

## Verify a received ZIP

From the directory containing `authored_pack.zip`, verify the ZIP, inspect the full result, or print the roots and verification status.

```bash
python3 -m authored_pack verify --pack authored_pack.zip
python3 -m authored_pack inspect --pack authored_pack.zip --json
python3 -m authored_pack inspect --pack authored_pack.zip --json --roots-only
```

If the payload fails verification, all three commands exit with an error. The JSON inspection commands report the reasons in `error.details.errors`.

## What Verification Means

Verification checks the presented pack against its manifest. It does not establish authorship, timestamp truth, secrecy, or signed provenance.

A pack can be changed and its hashes recomputed. To check that you received a particular pack, compare its reported root with the root you expected through a trusted channel.

Both directories and ZIP files can be verified. `verify` and `inspect` limit manifest size, artifact size, total payload bytes, and ZIP member count. Raise those limits explicitly with `--max-manifest-mib`, `--max-artifact-mib`, `--max-total-mib`, and `--max-zip-members`. `assemble` does not apply these receiver-side limits.

If you use `--derive-seed`, the result is deterministic. If the receipt is public, the derived bytes are reproducible rather than secret.

## Other Interfaces

### JSON

Commands with `--json` return a consistent envelope:

```json
{"ok":true,"command":"assemble","result":{...}}
{"ok":false,"command":"assemble","error":{"type":"ValueError","message":"..."}}
```

For verification status and both roots without the artifact preview, use `inspect --json --roots-only`.

### TUI

Use the optional TUI to stage notes, photos, or other manual sources:

```bash
python3 -B bin/authored_pack.py
```

Press `P` on the Sources screen to paste or drag a path. Canceling assembly keeps your staged inputs for another attempt.

It targets macOS and Linux terminals. Audio cues are best-effort.

### Consume a Source Bin

`consume-bin` drains a disposable staging folder into a pack:

```bash
python3 -m authored_pack consume-bin \
  --source-bin ./bins/source_bin \
  --out ./bins/authored_out
```

It randomly selects files and moves them into the completed pack. That selection is not a randomness or secrecy claim. By default it consumes 7 files and refuses to leave fewer than 50; `--allow-low-bin` waives that floor.

Compatibility aliases `stamp` and `stamp-bin` remain available, but the public verbs are `assemble` and `consume-bin`.

## Why the Name Changed

An earlier version was called `Entropy Pack Stamper`.

The name was wrong. It implied randomness and security properties the tool did not have.

What remained was the useful part—deterministic assembly of a small artifact set into one reviewable pack. Not an entropy source. Not a proof system. Not an attestation engine.

## Project

Current release: [`v0.2.7`](https://github.com/aaronday-systems/authored-pack/releases/tag/v0.2.7).

Authored Pack is open source under the [Apache License 2.0](LICENSE).

- [Contributing](CONTRIBUTING.md)
- [Security policy](SECURITY.md)
- [Canonical demo](docs/CANONICAL_DEMO.md)
- [Release notes](docs/RELEASE_NOTES_v0.2.7.md)
- [Design log](DESIGN_LOG.md)
