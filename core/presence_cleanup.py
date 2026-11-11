"""Bounded source cleanup. Never deletes controls, ledgers or consumption receipts.

Triggers share the source deletion transaction. SQL expressions below are internal
constants; caller IDs are bound parameters, never interpolated into SQL.
"""
import re


def exists(c, table):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())


def source_statements(sid, cid, *, actions, ledger):
    owner = f'source_id={sid} AND conversation_id={cid}'
    keys = f'SELECT send_key FROM presence_intent_source WHERE {owner}'
    if ledger:
        keys += f' UNION SELECT send_key FROM proactive_sent WHERE message_id={sid} AND conversation_id={cid}'
    events = f'SELECT event_id FROM presence_input_source WHERE {owner}'
    dependent = f'''EXISTS(SELECT 1 FROM presence_opinion_revision WHERE {owner})
        OR EXISTS(SELECT 1 FROM presence_topic_feedback WHERE {owner} OR send_key IN ({keys}))
        OR EXISTS(SELECT 1 FROM presence_attention_source WHERE {owner})
        OR EXISTS(SELECT 1 FROM presence_input_source WHERE {owner})
        OR EXISTS(SELECT 1 FROM presence_intent_source WHERE {owner})'''
    statements = [f'UPDATE presence_control SET revision=revision+1 WHERE id=1 AND ({dependent})']
    if actions:
        statements.append(f'''UPDATE pending_actions SET status='cancelled',reviewed_ready=0
            WHERE status IN ('pending','deferred') AND id IN
            (SELECT action_id FROM presence_intent WHERE send_key IN ({keys}))''')
    statements += [
        f"UPDATE presence_intent SET text='',source_ref='deleted_source' WHERE send_key IN ({keys}) AND source_ref<>'deleted_source'",
        f'DELETE FROM presence_motivation_intent WHERE send_key IN ({keys})',
        f'DELETE FROM presence_intent_topic WHERE send_key IN ({keys})',
        f'''UPDATE presence_attention SET score=0 WHERE conversation_id={cid}
            AND topic IN (SELECT topic FROM presence_attention_source WHERE {owner})''',
        f'''UPDATE presence_social SET drive=0 WHERE id=1 AND EXISTS
            (SELECT 1 FROM presence_social_source WHERE event_id IN ({events}))''',
        f'DELETE FROM presence_social_source WHERE event_id IN ({events})',
        f'DELETE FROM presence_attention_source WHERE {owner}',
        f'DELETE FROM presence_opinion_revision WHERE {owner}',
        f'DELETE FROM presence_topic_feedback WHERE {owner} OR send_key IN ({keys})',
        f'DELETE FROM presence_intent_source WHERE {owner}',
        f'DELETE FROM presence_input_source WHERE {owner}',
    ]
    return statements


def conversation_statements(cid, *, actions):
    keys = f'SELECT send_key FROM presence_intent_owner WHERE conversation_id={cid}'
    statements = [f'''UPDATE presence_control SET revision=revision+1 WHERE id=1 AND (
        EXISTS(SELECT 1 FROM presence_attention WHERE conversation_id={cid}) OR
        EXISTS(SELECT 1 FROM presence_opinion_revision WHERE conversation_id={cid}) OR
        EXISTS(SELECT 1 FROM presence_topic_feedback WHERE conversation_id={cid}) OR
        EXISTS(SELECT 1 FROM presence_intent_owner WHERE conversation_id={cid}))''']
    if actions:
        statements.append(f"UPDATE pending_actions SET status='cancelled',reviewed_ready=0 WHERE target_conversation_id={cid} AND status IN ('pending','deferred')")
    statements += [
        f"UPDATE presence_intent SET text='',source_ref='deleted_source' WHERE send_key IN ({keys}) AND source_ref<>'deleted_source'",
        f'DELETE FROM presence_motivation_intent WHERE send_key IN ({keys})',
        f'DELETE FROM presence_intent_topic WHERE send_key IN ({keys})',
        f'''UPDATE presence_social SET drive=0 WHERE id=1 AND EXISTS
            (SELECT 1 FROM presence_social_source WHERE event_id IN
              (SELECT event_id FROM presence_input_source WHERE conversation_id={cid}))''',
        f'''DELETE FROM presence_social_source WHERE event_id IN
              (SELECT event_id FROM presence_input_source WHERE conversation_id={cid})''',
        f'DELETE FROM presence_input_source WHERE conversation_id={cid}',
        f'DELETE FROM presence_intent_source WHERE conversation_id={cid}',
        f'DELETE FROM presence_intent_owner WHERE conversation_id={cid}',
        f'DELETE FROM presence_attention_source WHERE conversation_id={cid}',
        f'DELETE FROM presence_attention WHERE conversation_id={cid}',
        f'DELETE FROM presence_opinion_revision WHERE conversation_id={cid}',
        f'DELETE FROM presence_topic_feedback WHERE conversation_id={cid}',
    ]
    return statements


def install(c, *, backfill=True):
    for sql in (
        'CREATE TABLE IF NOT EXISTS presence_input_source(event_id TEXT UNIQUE,source_id INTEGER PRIMARY KEY,conversation_id INTEGER NOT NULL)',
        'CREATE TABLE IF NOT EXISTS presence_attention_source(conversation_id INTEGER NOT NULL,topic TEXT NOT NULL,source_id INTEGER NOT NULL,PRIMARY KEY(conversation_id,topic))',
        'CREATE TABLE IF NOT EXISTS presence_social_source(id INTEGER PRIMARY KEY CHECK(id=1),event_id TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS presence_intent_owner(send_key TEXT PRIMARY KEY,conversation_id INTEGER NOT NULL)',
        'CREATE TABLE IF NOT EXISTS presence_intent_source(send_key TEXT PRIMARY KEY,source_id INTEGER NOT NULL,conversation_id INTEGER NOT NULL)',
    ):
        c.execute(sql)
    actions, ledger = exists(c,'pending_actions'), exists(c,'proactive_sent')
    if actions and backfill:
        # Recover exact old canonical references only; never infer scalar origins.
        for row in c.execute('''SELECT i.send_key,i.source_ref,a.target_conversation_id cid
                FROM presence_intent i JOIN pending_actions a ON a.id=i.action_id
                WHERE a.target_conversation_id IS NOT NULL AND i.source_ref<>'deleted_source' ''').fetchall():
            c.execute('INSERT OR IGNORE INTO presence_intent_owner VALUES(?,?)',(row['send_key'],row['cid']))
            match = re.fullmatch(r'user_message:([1-9][0-9]*):.+',row['source_ref'])
            if match:
                c.execute('INSERT OR IGNORE INTO presence_intent_source VALUES(?,?,?)',
                          (row['send_key'],int(match[1]),row['cid']))
    for name,target,statements in (
        ('presence_source_deleted','messages',source_statements('OLD.id','OLD.conversation_id',actions=actions,ledger=ledger)),
        ('presence_conversation_deleted','conversations',conversation_statements('OLD.id',actions=actions)),
    ):
        c.execute('DROP TRIGGER IF EXISTS '+name)
        c.execute(f'CREATE TRIGGER {name} AFTER DELETE ON {target} BEGIN '+ ';'.join(statements)+'; END')


def cleanup_sources(c, conversation_id):
    """Reconcile older orphan rows for this one explicit scope; no message deletion."""
    install(c,backfill=False)
    before = c.total_changes
    tables = ('presence_opinion_revision','presence_topic_feedback','presence_attention_source',
              'presence_input_source','presence_intent_source')
    ids = set()
    for table in tables:
        ids.update(row[0] for row in c.execute(f'''SELECT source_id FROM {table} d
            WHERE conversation_id=? AND NOT EXISTS(SELECT 1 FROM messages m
              WHERE m.id=d.source_id AND m.conversation_id=d.conversation_id AND m.role='user')''',(conversation_id,)))
    if exists(c,'proactive_sent'):
        ids.update(row[0] for row in c.execute('''SELECT s.message_id FROM proactive_sent s
            JOIN presence_topic_feedback f ON f.send_key=s.send_key
            WHERE s.conversation_id=? AND f.conversation_id=?
              AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.id=s.message_id AND m.conversation_id=s.conversation_id)''',
            (conversation_id,conversation_id)))
    for source_id in sorted(ids):
        for sql in source_statements(':sid',':cid',actions=exists(c,'pending_actions'),ledger=exists(c,'proactive_sent')):
            c.execute(sql,dict(sid=source_id,cid=conversation_id))
    if not c.execute('SELECT 1 FROM conversations WHERE id=?',(conversation_id,)).fetchone():
        for sql in conversation_statements(':cid',actions=exists(c,'pending_actions')):
            c.execute(sql,dict(cid=conversation_id))
    return c.total_changes-before
