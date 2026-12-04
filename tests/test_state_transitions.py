from pathlib import Path
import json
import os
import subprocess
import sys
from unittest import mock

import pytest
from authored_pack import binmode, pack
from tests.support import load_tui_module
from tests.test_tui_operator_safety import DummyStdScr, ImmediateThread


def state_module():
    m = load_tui_module('state_transitions')
    return m, m.AppState(theme=m.Theme(normal=0, reverse=0, header=0))


def test_import_review_cancel_preserves_active_input_and_staged_source(tmp_path):
    m, state = state_module()
    state.assemble_config.input_path = '/original'
    source = tmp_path / 'new.txt'
    source.write_text('new source')
    m._open_assemble_panel(state)
    m._apply_drop_actions_to_state(state, m._prepare_drop_actions([str(source)], apply_mode='sources'), play_sfx=False)
    assert state.assemble_panel_draft.input_mode == 'sources'
    assert state.assemble_config.input_mode == 'folder'
    m._close_assemble_panel(state)
    assert state.assemble_config.input_path == '/original'
    assert len(state.authored_sources) == 1
    assert any('stay staged' in msg for msg in state.drop_last_msgs)


def test_folder_drop_draft_does_not_change_active_path_fallback(tmp_path):
    m, state = state_module()
    original, new = tmp_path / 'original', tmp_path / 'new'
    original.mkdir(); new.mkdir()
    state.last_input_dir = original
    m._open_assemble_panel(state)
    m._apply_drop_actions_to_state(state, [m.DropPreparedAction(message='Input dir set: new', success=True, input_dir=new)], play_sfx=False)
    assert state.assemble_panel_draft.input_path == str(new)
    m._close_assemble_panel(state)
    assert m._effective_assemble_input(state) == str(original)


def test_drop_replaced_bytes_at_same_path_are_imported_again(tmp_path):
    m, state = state_module()
    state.drop_dir = tmp_path
    m._select_screen(state, m.SCREEN_SOURCES)
    path = tmp_path / 'same.txt'
    path.write_text('first')
    with mock.patch.object(m.threading, 'Thread', ImmediateThread):
        m._poll_drop_dir(state); m._drain_drop_results(state)
        path.write_text('other')  # Same path and size; different bytes.
        m._poll_drop_dir(state); m._drain_drop_results(state)
    assert len(state.authored_sources) == 2
    assert len(state.drop_seen) == 2


def test_pending_quit_waits_and_completed_import_requires_discard_confirmation():
    m, state = state_module()
    state.drop_worker_busy = True
    with mock.patch.object(m, '_prompt_bool_curses') as prompt:
        assert m.handle_key(DummyStdScr(), state, ord('q'))
        prompt.assert_not_called()
    state.status = 'Done.'
    state.log_lines = ['ASSEMBLE RESULT // created', 'saved result']
    state.drop_results.put(([m.DropPreparedAction(message='Not usable: file', terminal=True)], False))
    m._drain_drop_results(state)
    assert state.status == 'Done.'
    assert 'saved result' in '\n'.join(m._selection_preview(state, 'Assemble', width=80, height=20))


def test_hard_interruption_preserves_original_mapping_and_restart_restores(tmp_path):
    source = tmp_path / 'bin'; source.mkdir()
    (source / 'nested').mkdir()
    original = source / 'nested' / 'original.txt'; original.write_text('irreplaceable original')
    program = '''from pathlib import Path
import os, sys
from authored_pack import binmode
binmode.assemble_pack = lambda **kwargs: os._exit(91)
binmode.consume_from_source_bin(source_bin=Path(sys.argv[1]),out_dir=Path(sys.argv[2]),count=1,min_remaining=0)
'''
    result = subprocess.run([sys.executable, '-c', program, str(source), str(tmp_path / 'out')])
    assert result.returncode == 91
    journal = next((source / '.authored_pack_stage').glob('*.recovery.json'))
    item = json.loads(journal.read_text())['items'][0]
    assert item['source_relpath'] == 'nested/original.txt'
    assert not original.exists()
    binmode._recover_interrupted_bin(source.resolve())
    assert original.read_text() == 'irreplaceable original'
    assert not journal.exists()
    # Ordinary command after recovery consumes and publishes a verifiable copy.
    res = binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    assert pack.verify_pack(res.assembled.pack_dir).ok
    assert (res.assembled.pack_dir / 'payload' / '01__original.txt').read_text() == 'irreplaceable original'


def test_interrupted_recovery_does_not_overwrite_original_collision(tmp_path):
    source = tmp_path / 'bin'; source.mkdir()
    original = source / 'original.txt'; original.write_text('original')
    with mock.patch.object(binmode, 'assemble_pack', side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    original.write_text('replacement')
    with pytest.raises(binmode.BinRecoveryError, match='occupied'):
        binmode._recover_interrupted_bin(source.resolve())
    assert original.read_text() == 'replacement'
    assert next((source / '.authored_pack_stage').glob('bin_*/01__original.txt')).read_text() == 'original'


def test_replacement_restart_restores_only_verified_backup(tmp_path):
    source = tmp_path / 'input'; source.mkdir(); (source / 'a.txt').write_text('alpha')
    first = pack.assemble_pack(input_dir=source, out_dir=tmp_path / 'out', created_at_utc='2026-01-01T00:00:00Z')
    backup = first.pack_dir.parent / f'.ap-reuse-backup-{first.root_sha256}'
    first.pack_dir.rename(backup)
    restarted = pack.assemble_pack(input_dir=source, out_dir=tmp_path / 'out', created_at_utc='2026-01-01T00:00:00Z')
    assert restarted.root_sha256 == first.root_sha256
    assert pack.verify_pack(restarted.pack_dir).ok
    assert not backup.exists()
    backup.mkdir()
    with pytest.raises(ValueError, match='backup failed verification'):
        pack.assemble_pack(input_dir=source, out_dir=tmp_path / 'out', created_at_utc='2026-01-01T00:00:00Z')
    assert pack.verify_pack(first.pack_dir).ok


@pytest.mark.parametrize("failure", ["_file_sha256", "_write_recovery"])
def test_premove_failure_leaves_no_blocking_empty_stage(tmp_path, failure):
    source = tmp_path / 'bin'; source.mkdir()
    original = source / 'original.txt'; original.write_text('original')
    with mock.patch.object(binmode, failure, side_effect=OSError('pre-move failure')):
        with pytest.raises(OSError, match='pre-move failure'):
            binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    assert original.read_text() == 'original'
    assert not list((source / '.authored_pack_stage').iterdir())
    res = binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    assert pack.verify_pack(res.assembled.pack_dir).ok


def test_hard_exit_during_success_cleanup_keeps_verified_published_copies(tmp_path):
    source = tmp_path / 'bin'; source.mkdir()
    (source / 'a.txt').write_text('alpha'); (source / 'b.txt').write_text('beta')
    program = """from pathlib import Path
import os, sys
from authored_pack import binmode
real = binmode.shutil.rmtree
def interrupted(path, *args, **kwargs):
    path = Path(path)
    if '.authored_pack_stage' in path.parts:
        next(path.iterdir()).unlink()
        os._exit(92)
    return real(path, *args, **kwargs)
binmode.shutil.rmtree = interrupted
binmode.consume_from_source_bin(source_bin=Path(sys.argv[1]),out_dir=Path(sys.argv[2]),count=2,min_remaining=0)
"""
    result = subprocess.run([sys.executable, '-c', program, str(source), str(tmp_path / 'out')])
    assert result.returncode == 92
    published = next((tmp_path / 'out').glob('[!.]*'))
    assert pack.verify_pack(published).ok
    assert sorted(p.read_text() for p in (published / 'payload').iterdir()) == ['alpha', 'beta']
    binmode._recover_interrupted_bin(source.resolve())
    assert not list((source / '.authored_pack_stage').iterdir())
    assert pack.verify_pack(published).ok


def test_unchanged_landing_files_reuse_digest_until_file_version_changes(tmp_path):
    m, state = state_module()
    state.drop_dir = tmp_path
    folder = tmp_path / 'folder'; folder.mkdir()
    path = folder / 'same.txt'; path.write_text('first')
    with mock.patch.object(m, '_sha256_hex_path', wraps=m._sha256_hex_path) as hashing, mock.patch.object(m, '_queue_drop_paths'):
        m._poll_drop_dir(state)
        assert hashing.call_count == 1
        m._poll_drop_dir(state)
        assert hashing.call_count == 1  # idle polls inspect metadata, not contents
        old = path.stat()
        path.write_text('other')
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        m._poll_drop_dir(state)
        assert hashing.call_count == 2  # ctime detects same-size/restored-mtime edits


def test_hard_exit_before_journal_does_not_strand_empty_stage(tmp_path):
    source = tmp_path / 'bin'; source.mkdir()
    original = source / 'original.txt'; original.write_text('original')
    program = """from pathlib import Path
import os, sys
from authored_pack import binmode
binmode._file_sha256 = lambda path: os._exit(93)
binmode.consume_from_source_bin(source_bin=Path(sys.argv[1]),out_dir=Path(sys.argv[2]),count=1,min_remaining=0)
"""
    result = subprocess.run([sys.executable, '-c', program, str(source), str(tmp_path / 'out')])
    assert result.returncode == 93
    assert original.read_text() == 'original'
    assert not list((source / '.authored_pack_stage').iterdir())
    resumed = binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    assert pack.verify_pack(resumed.assembled.pack_dir).ok


def test_hard_exit_after_recovery_link_finishes_idempotently(tmp_path):
    source = tmp_path / 'bin'; source.mkdir()
    original = source / 'original.txt'; original.write_text('original')
    with mock.patch.object(binmode, 'assemble_pack', side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    program = """from pathlib import Path
import os, sys
from authored_pack import binmode
real = binmode.os.link
def interrupted(*args, **kwargs):
    real(*args, **kwargs)
    os._exit(94)
binmode.os.link = interrupted
binmode._recover_interrupted_bin(Path(sys.argv[1]).resolve())
"""
    result = subprocess.run([sys.executable, '-c', program, str(source)])
    assert result.returncode == 94
    staged = next((source / '.authored_pack_stage').glob('bin_*/01__original.txt'))
    assert original.samefile(staged)
    binmode._recover_interrupted_bin(source.resolve())
    assert original.read_text() == 'original'
    assert not list((source / '.authored_pack_stage').iterdir())


def test_same_bytes_at_distinct_original_inode_still_requires_inspection(tmp_path):
    source = tmp_path / 'bin'; source.mkdir()
    original = source / 'original.txt'; original.write_text('original')
    with mock.patch.object(binmode, 'assemble_pack', side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            binmode.consume_from_source_bin(source_bin=source, out_dir=tmp_path / 'out', count=1, min_remaining=0)
    original.write_text('original')
    with pytest.raises(binmode.BinRecoveryError, match='occupied'):
        binmode._recover_interrupted_bin(source.resolve())
    assert original.read_text() == 'original'
