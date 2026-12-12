"""The local receipt component is versioned independently of memory storage."""

_CREATE_ID = 'ALTER TABLE naiyue_sessions ADD COLUMN create_request_id TEXT'
_CREATE_FINGERPRINT = '''ALTER TABLE naiyue_sessions ADD COLUMN create_fingerprint BLOB
    CONSTRAINT receipt_create_identity CHECK(
        (create_request_id IS NULL AND create_fingerprint IS NULL) OR
        (typeof(create_request_id)='text' AND length(create_request_id)=36
         AND typeof(create_fingerprint)='blob' AND length(create_fingerprint)=32))'''
_CREATE_INDEX = '''CREATE UNIQUE INDEX naiyue_create_request ON naiyue_sessions(create_request_id)
    WHERE create_request_id IS NOT NULL'''
_CREATE_TABLE = '''CREATE TABLE naiyue_message_admissions(
    session_id TEXT NOT NULL REFERENCES naiyue_sessions(session_id) ON DELETE CASCADE,
    request_id TEXT NOT NULL CHECK(length(request_id)=36),
    fingerprint BLOB NOT NULL CHECK(typeof(fingerprint)='blob' AND length(fingerprint)=32),
    run_id TEXT NOT NULL CHECK(length(run_id)>0),
    PRIMARY KEY(session_id,request_id))'''
_CREATE_VERSION = '''CREATE TABLE naiyue_request_admission_info(
    version INTEGER PRIMARY KEY CHECK(version=1))'''


def _normalized(statement):
    return ''.join(statement.lower().split())


def has_request_admissions(connection):
    columns = {row[1] for row in connection.execute('PRAGMA table_info(naiyue_sessions)')}
    expected = {'naiyue_message_admissions': _CREATE_TABLE, 'naiyue_create_request': _CREATE_INDEX,
                'naiyue_request_admission_info': _CREATE_VERSION}
    objects = dict(connection.execute('''SELECT name,sql FROM sqlite_master WHERE name IN
        ('naiyue_message_admissions','naiyue_create_request','naiyue_request_admission_info')'''))
    fields = {'create_request_id', 'create_fingerprint'}
    if not objects and not columns.intersection(fields):
        return False
    session_sql = connection.execute("SELECT sql FROM sqlite_master WHERE name='naiyue_sessions'").fetchone()
    constraint = _CREATE_FINGERPRINT.partition('ADD COLUMN ')[2]
    if (not fields <= columns or set(objects) != set(expected)
            or any(_normalized(objects[name] or '') != _normalized(sql) for name, sql in expected.items())
            or session_sql is None or _normalized(constraint) not in _normalized(session_sql[0])
            or [row[0] for row in connection.execute('SELECT version FROM naiyue_request_admission_info')] != [1]):
        raise ValueError('invalid_request_admission_schema')
    return True


def initialize_request_admissions(connection):
    with connection:
        connection.execute('BEGIN IMMEDIATE')
        for statement in (_CREATE_ID, _CREATE_FINGERPRINT, _CREATE_INDEX, _CREATE_TABLE, _CREATE_VERSION):
            connection.execute(statement)
        connection.execute('INSERT INTO naiyue_request_admission_info VALUES(1)')
        has_request_admissions(connection)
