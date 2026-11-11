"""Read-only waiting explanations and original callback deadlines."""
from datetime import datetime


def initialize(c):
    c.execute('''CREATE TABLE IF NOT EXISTS autonomy_schedule_origin (
        thought_id INTEGER PRIMARY KEY REFERENCES autonomy_thought(id) ON DELETE CASCADE,
        requested_due REAL NOT NULL, exact INTEGER NOT NULL)''')
    from core.autonomous_presence import reminder_time
    from time_context import parse_timestamp
    for row in c.execute('''SELECT t.*,m.created_at FROM autonomy_thought t LEFT JOIN messages m ON m.id=t.source
        LEFT JOIN autonomy_schedule_origin o ON o.thought_id=t.id WHERE t.kind='reminder' AND o.thought_id IS NULL''').fetchall():
        when=parse_timestamp(row['created_at']) if row['created_at'] else None
        original=reminder_time(row['basis'],when) if when else None
        c.execute('INSERT INTO autonomy_schedule_origin VALUES(?,?,?)',
                  (row['id'],original.timestamp() if original else row['due'],int(original is not None)))


def remember(c,key,due):
    c.execute('''INSERT OR IGNORE INTO autonomy_schedule_origin SELECT id,?,1 FROM autonomy_thought
        WHERE dedupe=? AND kind='reminder' ''',(due,key))


def original_summary(c,cid):
    from core.virtual_world import fingerprint
    row=c.execute('''SELECT t.*,o.requested_due,o.exact FROM autonomy_thought t
        LEFT JOIN autonomy_schedule_origin o ON o.thought_id=t.id WHERE t.cid=? AND t.kind='reminder'
        AND t.status IN ('held','ready','generating','silent')
        AND t.reason NOT IN ('context_changed','expired','conversation_started') ORDER BY
        (t.status='silent'),t.due LIMIT 1''',(cid,)).fetchone()
    if not row:
        return ''
    source=c.execute("SELECT * FROM messages WHERE id=? AND conversation_id=? AND role='user'",(row['source'],cid)).fetchone()
    if not source or fingerprint(source)!=row['source_digest']:
        return ''
    due=row['requested_due'] if row['requested_due'] is not None else row['due']
    label='原约定' if row['exact'] else '此前登记时间（原约定待核对）'
    result=label+'：'+datetime.fromtimestamp(due).astimezone().strftime('%m-%d %H:%M:%S')
    if row['status']=='silent':
        return result+'；本次重试已停止，不会回放旧正文。'
    if row['attempts'] and row['reason']!='preparing':
        return result+'；已尝试'+str(row['attempts'])+'次，下一次重新生成不早于 '+datetime.fromtimestamp(row['due']).astimezone().strftime('%H:%M:%S')+'。'
    return result+'；到时仍检查输入、模型和发送许可。'


WORLD_ERRORS={
    'vague_activity_title':'还没有选定具体小活动',
    'vague_activity_goal':'收尾条件还没有说明完成后的状态',
    'missing_activity_plan':'没有说明下一步或收尾目标',
    'vague_activity_step':'下一步缺少具体动作',
    'missing_activity_step':'没有说明实际尝试的步骤',
    'activity_step_changed':'实际步骤偏离了原先打算',
    'unrelated_activity_result':'结果没有对应实际步骤',
    'repeated_activity_step':'重复了已经做过的步骤',
    'inconsistent_activity_outcome':'活动状态与结果不一致',
    'repeated_world_step':'重复了已经做过的步骤',
    'repeated_activity_start':'又想重开刚结束的同一件事',
    'activity_goal_changed':'收尾目标与原先记录不一致',
    'incomplete_activity_close':'完成状态与下一步打算互相矛盾',
    'activity_needs_resolution':'这件事需要收尾或先休息',
    'repeated_world_plan':'想法和已有记录重复',
    'abstract_expression':'这次构思偏抽象',
    'policy_blocked':'这次构思未通过独立审核',
    'world_plan_failed':'这次生活构思没有完成',
    'waiting_local_model':'本地模型尚未恢复',
    'provider_unavailable':'模型服务暂不可用',
    'model_empty_response':'模型未提供生活构思正文',
    'model_response_incomplete':'模型返回的生活构思不完整',
    'model_refused':'模型未提供本次生活构思',
    'stale_or_invalid_plan':'这次构思与当前记录不一致',
}


def life_wait(c,now):
    state=c.execute('SELECT * FROM virtual_world_state WHERE id=1').fetchone()
    if not state:
        return ''
    error=WORLD_ERRORS.get(state['last_error'],'构思暂未完成') if state['last_error'] else ''
    prefix=('上次'+error+'，保留已有生活记录；') if error else '还没有准备好新的分享；'
    if state['next_due']>now:
        return prefix+'下次构思不早于 '+datetime.fromtimestamp(state['next_due']).astimezone().strftime('%H:%M:%S')+'，不代表届时一定发送。'
    return prefix+'会在聊天与当前活动允许时继续构思。'
