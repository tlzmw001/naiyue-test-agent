import json
import sqlite3
from contextlib import closing, contextmanager

import pytest

from naiyue_test_agent.memory_settings import MemorySettings
from naiyue_test_agent.storage.backup_schema import check_snapshot
from naiyue_test_agent.storage.database import Database
from naiyue_test_agent.storage.memory import MemoryRepo
from naiyue_test_agent.storage.memory_sql import memory_wiki_schema
from naiyue_test_agent.storage.personal_database import APPLICATION_ID
from test_memory_lifecycle import source
from test_memory_readonly import memory, seed_wiki


def test_personal_format5_upgrade_rechecks_version_after_waiting_for_other_owner(tmp_path, monkeypatch):
    path = tmp_path / 'personal.sqlite'
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f'PRAGMA application_id={APPLICATION_ID}')
        connection.execute('PRAGMA user_version=5')
        memory_wiki_schema.create(connection, scope='personal', workspace_id=None, now=1, format_version=5)
        generation = connection.execute('SELECT generation_id FROM naiyue_memory_info').fetchone()[0]
        connection.commit()

    settings = MemorySettings()
    with Database.open_personal(path, settings) as first, Database.open_personal(path, settings) as second:
        transaction = first.transaction
        other_results = []

        @contextmanager
        def acquire_after_other_owner(*, write=False):
            if write and not other_results:
                other_results.append(MemoryRepo(second).prepare_wiki(now=2))
            with transaction(write=write) as connection:
                yield connection

        monkeypatch.setattr(first, 'transaction', acquire_after_other_owner)
        result = MemoryRepo(first).prepare_wiki(now=3)
        assert result == {'generation_id': generation, 'backup': None}
        assert other_results[0]['generation_id'] == generation
        assert len(list(tmp_path.glob('personal.sqlite.format5-*.sqlite'))) == 1
        assert first.connection.execute('PRAGMA user_version').fetchone()[0] == 6


def test_snapshot_rejects_malformed_message_ranges(memory, tmp_path):
    store, _, workspace_id, _ = memory
    store.memory.prepare_wiki(now=1)
    with store.database.transaction() as connection:
        assert connection.execute('SELECT version FROM naiyue_store_info').fetchone()[0] == 27
    seed_wiki(store.database.connection, 1, workspace_id=workspace_id)
    snapshot = tmp_path / 'snapshot.sqlite'
    with closing(sqlite3.connect(snapshot)) as destination:
        store.database.connection.backup(destination)
        destination.execute("""UPDATE naiyue_memory_sources SET evidence_format=2,
            quote=NULL, start_offset=NULL, end_offset=NULL, visible_ranges_json=?""", ('{"start":1}',))
        destination.commit()
    with pytest.raises(ValueError, match='memory_invalid_format'):
        check_snapshot(snapshot)


@pytest.mark.parametrize('ranges', [[], [1], [[False, 3]], [[-2, 4]], [[2, 4], [3, 5]], [[0, 2, 3]]])
def test_detail_rejects_corrupt_range_without_reading_its_text(memory, ranges):
    store, access, workspace, _ = memory
    ref = source(access, 'caller', text='0123456789')
    row = dict(ref, source_workspace_id=workspace, role='human', reply_id=None, tool_call_id=None,
               occurred_at=1, evidence_format=2, visible_ranges_json=json.dumps(ranges))
    detail = store.conversation.source_reference(workspace, row, detail=True)
    assert detail['available'] is False
    assert detail['reason'] == 'source_changed_or_not_visible'
    assert 'parts' not in detail
