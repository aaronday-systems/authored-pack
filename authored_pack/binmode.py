from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from .pack import AssembleResult, assemble_pack


def _paths_overlap(a: Path, b: Path) -> bool:
    ra = Path(a).expanduser().resolve()
    rb = Path(b).expanduser().resolve()
    return ra == rb or ra.is_relative_to(rb) or rb.is_relative_to(ra)


_DEFAULT_EXCLUDE_DIRS = {
    ".authored_pack_failed",
    ".authored_pack_stage",
    ".eps_used",
    "__MACOSX",
}

_DEFAULT_EXCLUDE_FILES = {
    ".DS_Store",
    "Thumbs.db",
}


@dataclass(frozen=True)
class ConsumedItem:
    src_path: Path
    staged_path: Path


@dataclass(frozen=True)
class ConsumeBinResult:
    assembled: AssembleResult
    source_bin: Path
    consumed: Tuple[ConsumedItem, ...]
    bin_files_before: int
    bin_files_after: int

    @property
    def stamp(self) -> AssembleResult:
        return self.assembled


class BinRecoveryError(RuntimeError):
    pass


def _iter_source_bin_files(
    source_bin: Path,
    *,
    recursive: bool = True,
    include_hidden: bool = False,
    exclude_dirs: Optional[Sequence[str]] = None,
    exclude_files: Optional[Sequence[str]] = None,
) -> Iterable[Path]:
    source_bin = Path(source_bin)
    ex_dirs = set(_DEFAULT_EXCLUDE_DIRS)
    ex_files = set(_DEFAULT_EXCLUDE_FILES)
    if exclude_dirs:
        ex_dirs |= {str(x) for x in exclude_dirs}
    if exclude_files:
        ex_files |= {str(x) for x in exclude_files}

    it = source_bin.rglob("*") if recursive else source_bin.glob("*")
    for p in it:
        try:
            rel_parts = p.relative_to(source_bin).parts
        except Exception:
            rel_parts = ()
        if not include_hidden and any(str(part).startswith(".") for part in rel_parts):
            continue
        if any(part in ex_dirs for part in rel_parts):
            continue
        if p.name in ex_files:
            continue
        try:
            if p.is_file() and not p.is_symlink():
                yield p
        except OSError:
            continue


def _unique_stage_name(stage_dir: Path, base_name: str) -> Path:
    base = base_name.strip() or "source.bin"
    base = base.replace("/", "_")
    dst = stage_dir / base
    if not dst.exists():
        return dst
    stem = dst.stem or "source"
    suf = dst.suffix
    for i in range(1, 10_000):
        cand = stage_dir / f"{stem}_{i}{suf}"
        if not cand.exists():
            return cand
    # Last resort: random suffix.
    return stage_dir / f"{stem}_{secrets.token_hex(4)}{suf}"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_recovery(path: Path, record: dict) -> None:
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(record, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _recover_interrupted_bin(source_bin: Path) -> None:
    """Restore only journaled, byte-verified originals without replacing paths.

    Unjournaled legacy stages and collisions remain intact and are reported.
    This is also the ordinary consume-bin restart path; no separate daemon.
    """
    stage_root = source_bin / ".authored_pack_stage"
    failed_root = source_bin / ".authored_pack_failed"
    for root in (stage_root, failed_root):
        if root.is_symlink():
            raise BinRecoveryError(f"recovery path is a symlink; inspect manually: {root}")
    for journal in sorted(stage_root.glob("*.recovery.json")):
        try:
            if journal.is_symlink():
                raise ValueError("journal is a symlink")
            record = json.loads(journal.read_text(encoding="utf-8"))
            name = journal.name.removesuffix(".recovery.json")
            if record["stage_name"] != name or Path(name).name != name:
                raise ValueError("invalid stage identity")
            pid = record.get("pid")
            if pid:
                try:
                    os.kill(int(pid), 0)
                except ProcessLookupError:
                    pass
                else:
                    raise ValueError("consume process is still running")
            locations = [stage_root / name, failed_root / name]
            stages = [path for path in locations if path.exists() or path.is_symlink()]
            if len(stages) > 1 or any(path.is_symlink() for path in stages):
                raise ValueError("ambiguous staging directories")
            stage = stages[0] if stages else locations[0]
            for item in record["items"]:
                rel = Path(item["source_relpath"])
                if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                    raise ValueError("invalid original path")
                src = source_bin / rel
                if not src.resolve().is_relative_to(source_bin) or src.is_symlink():
                    raise ValueError(f"original path escapes source bin: {src}")
                filename = item["staged_name"]
                if Path(filename).name != filename:
                    raise ValueError("invalid staged path")
                staged = stage / filename
                if staged.is_symlink():
                    raise ValueError(f"staged file is a symlink: {staged}")
                if staged.exists():
                    if _file_sha256(staged) != item["sha256"]:
                        raise ValueError(f"staged bytes changed: {staged}")
                    if src.exists():
                        if src.samefile(staged):
                            staged.unlink()  # A recovery link was published before interruption.
                            continue
                        raise ValueError(f"original path occupied; both copies kept: {src}")
                    src.parent.mkdir(parents=True, exist_ok=True)
                    # Exclusive hard-link publication cannot overwrite a collision.
                    os.link(staged, src, follow_symlinks=False)
                    staged.unlink()
                elif src.is_file() and _file_sha256(src) == item["sha256"]:
                    pass  # Not moved yet, or a previous recovery restored it.
                elif record.get("published_pack"):
                    pack = Path(record["published_pack"])
                    from .pack import verify_pack
                    if not verify_pack(pack).ok or _file_sha256(pack / "payload" / filename) != item["sha256"]:
                        raise ValueError(f"missing original and no verified published copy: {src}")
                else:
                    raise ValueError(f"missing original and staged copy: {src}")
            if stage.exists():
                stage.rmdir()  # Unknown contents are never removed automatically.
            journal.unlink()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise BinRecoveryError(f"consume-bin recovery needs inspection at {journal}: {exc}") from exc
    leftovers = [p for root in (stage_root, failed_root) if root.exists()
                 for p in root.iterdir() if p.is_dir() or p.is_symlink() or p.name.endswith(".recovery.json")]
    if leftovers:
        raise BinRecoveryError("unreconciled consume-bin recovery paths (preserved): " + ", ".join(map(str, leftovers)))


def consume_from_source_bin(
    *,
    source_bin: Path,
    out_dir: Path,
    count: int = 7,
    min_remaining: int = 50,
    allow_low_bin: bool = False,
    recursive: bool = True,
    include_hidden: bool = False,
    zip_pack: bool = True,
    derive_seed: bool = True,
    evidence_bundle: bool = True,
) -> ConsumeBinResult:
    """
    One-shot "push button" mode:
    - Randomly select N files from source_bin
    - Move-consume them (subtractive)
    - Assemble them as the payload of a new Authored Pack under out_dir

    Low-watermark policy:
    - By default, refuse to run if remaining files after consumption would drop below min_remaining.
      Set allow_low_bin=True to proceed with a warning.
    """
    source_bin = Path(source_bin).expanduser().resolve()
    out_dir = Path(out_dir).expanduser().resolve()
    if not source_bin.is_dir():
        raise ValueError(f"--source-bin must be a directory: {source_bin}")
    if _paths_overlap(source_bin, out_dir):
        raise ValueError("--source-bin and --out must not overlap")
    if count <= 0:
        raise ValueError(f"--count must be > 0, got: {count}")
    if min_remaining < 0:
        raise ValueError(f"--min-remaining must be >= 0, got: {min_remaining}")

    _recover_interrupted_bin(source_bin)
    candidates = list(
        _iter_source_bin_files(
            source_bin,
            recursive=recursive,
            include_hidden=bool(include_hidden),
        )
    )
    before = len(candidates)
    if before < count:
        raise ValueError(f"source bin has {before} files, need at least {count}")
    after = before - int(count)
    if after < min_remaining and not allow_low_bin:
        raise ValueError(
            f"source bin low-watermark: would leave {after} files after consuming {count} (min_remaining={min_remaining}). "
            "Use --allow-low-bin to proceed anyway."
        )

    rng = secrets.SystemRandom()
    chosen = list(rng.sample(candidates, int(count)))
    chosen.sort(key=lambda p: str(p))  # stable order for staging names / UX

    out_dir.mkdir(parents=True, exist_ok=True)
    stage_root = source_bin / ".authored_pack_stage"
    stage_root.mkdir(parents=True, exist_ok=True)
    stage_dir = stage_root / f"bin_{int(time.time())}_{secrets.token_hex(4)}"
    journal = stage_root / f"{stage_dir.name}.recovery.json"
    try:
        planned = [ConsumedItem(src_path=src, staged_path=stage_dir / f"{i:02d}__{src.name}")
                   for i, src in enumerate(chosen, start=1)]
        record = {"stage_name": stage_dir.name, "pid": os.getpid(), "items": [
            {"source_relpath": str(item.src_path.relative_to(source_bin)),
             "staged_name": item.staged_path.name, "sha256": _file_sha256(item.src_path)}
            for item in planned]}
        # Persist the full mapping before the first original leaves its path.
        _write_recovery(journal, record)
        # The journal is durable before the stage can exist, including hard exit.
        stage_dir.mkdir(parents=True, exist_ok=False)
    except BaseException:
        # No original has moved yet. Only remove our own empty stage; never
        # recursively remove unexpected contents or strand an unusable directory.
        try:
            stage_dir.rmdir()
        except OSError:
            pass
        else:
            journal.unlink(missing_ok=True)
            journal.with_suffix(".tmp").unlink(missing_ok=True)
        raise
    consumed: List[ConsumedItem] = []
    cleanup_stage_dir = False
    try:
        # Move files into a staging input_dir. assemble_pack will copy them into payload/.
        # After success we delete stage_dir, leaving only the pack copies (destructive/subtractive).
        for item in planned:
            src, dst = item.src_path, item.staged_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            consumed.append(ConsumedItem(src_path=src, staged_path=dst))

        # assemble_pack already enforces input_dir contains at least 1 artifact.
        assembled = assemble_pack(
            input_dir=stage_dir,
            out_dir=out_dir,
            include_hidden=bool(include_hidden),
            zip_pack=bool(zip_pack),
            derive_seed=bool(derive_seed),
            authored_sources_sha256=None,  # sources are the payload in this mode
            evidence_bundle=bool(evidence_bundle),
            write_seed_files=False,
            print_seed=False,
        )
        record["published_pack"] = str(assembled.pack_dir)
        record["pid"] = None
        _write_recovery(journal, record)
        cleanup_stage_dir = True
    except Exception as exc:
        record["pid"] = None
        _write_recovery(journal, record)
        # Recovery: put the staging tree back under a deterministic failure folder,
        # so a failed run does not silently destroy source material.
        cleanup_stage_dir = False
        failed_root = source_bin / ".authored_pack_failed" / stage_dir.name
        preserved_path: Path = failed_root
        try:
            failed_root.parent.mkdir(parents=True, exist_ok=True)
            # Preserve the whole staging directory with whatever remains unrecovered.
            shutil.move(str(stage_dir), str(failed_root))
            preserved_path = failed_root
        except Exception:
            try:
                nested_preserve = failed_root / stage_dir.name
                failed_root.mkdir(parents=True, exist_ok=True)
                shutil.move(str(stage_dir), str(nested_preserve))
                preserved_path = nested_preserve
            except Exception:
                preserved_path = stage_dir
        raise BinRecoveryError(
            f"consume-bin failed; preserved staged files at {preserved_path}: {exc}"
        ) from exc
    except BaseException:
        # Python interruption and process death must leave original bytes recoverable.
        record["pid"] = None
        _write_recovery(journal, record)
        raise
    finally:
        if cleanup_stage_dir:
            try:
                shutil.rmtree(stage_dir)
                journal.unlink()
            except Exception:
                pass

    # Post-run counts are best-effort (bin contents changed).
    try:
        after_count = len(list(_iter_source_bin_files(source_bin, recursive=recursive, include_hidden=bool(include_hidden))))
    except Exception:
        after_count = -1

    return ConsumeBinResult(
        assembled=assembled,
        source_bin=source_bin,
        consumed=tuple(consumed),
        bin_files_before=before,
        bin_files_after=after_count,
    )


# Python compatibility aliases for older imports/tests.
BinStampResult = ConsumeBinResult
stamp_from_source_bin = consume_from_source_bin
