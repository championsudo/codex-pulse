"""Synthetic sources only: no test reads personal agent data."""
import csv
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from usage import UsageIndex
from providers import parse_claude, parse_opencode, paseo_links
from server import export_csv

NOW = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)
T = NOW.timestamp()
SECRET = "PRIVATE_BODY_SENTINEL_NOT_FOR_API"

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.codex = self.root/'codex'; self.claude = self.root/'claude'; self.paseo = self.root/'paseo'; self.oc = self.root/'opencode'
        self.index = UsageIndex(self.codex, 'UTC', paseo_home=self.paseo, claude_home=self.claude, opencode_home=self.oc, zcode_home=self.root / "zcode")
    def write(self, path, rows):
        path.parent.mkdir(parents=True,exist_ok=True); path.write_text(''.join(json.dumps(r)+'\n' for r in rows)); return path
    def cuser(self, i, dt=0, content=None, **kw):
        return dict(type='user', uuid=i, sessionId='same', timestamp=T+dt, message={'content': content or SECRET}, **kw)
    def cassistant(self, mid='m', dt=10, stop='end_turn', tokens=None, **kw):
        return dict(type='assistant', sessionId='same', timestamp=T+dt, message={'id':mid,'model':'model-c','content':[{'type':'text','text':SECRET}], 'stop_reason':stop,'usage':tokens or {'input_tokens':10,'output_tokens':20}}, **kw)
    def snapshot(self, **kw):
        self.index.last_scan=0; return self.index.snapshot(days=kw.pop('days','all'), now=datetime.fromtimestamp(T+100,timezone.utc),**kw)
    def codex_log(self, sid='same', parent=None, source=None, root=None, originator=None):
        m={'id':sid,'timestamp':T-10}
        if parent:m['parent_thread_id']=parent
        if source:m['source']=source
        if originator is not None:m['originator']=originator
        p={'thread_id':sid,'response_id':'r-'+sid,'turn_id':'t','model':'model-x','usage':{'input_tokens':3,'output_tokens':7}}
        if root:p['session_id']=root
        return self.write(self.codex/'sessions'/f'{sid}.jsonl',[{'type':'session_meta','timestamp':T,'payload':m},{'type':'event_msg','timestamp':T,'payload':{'type':'task_started','turn_id':'t'}},{'type':'token_usage_record','timestamp':T+3,'payload':p},{'type':'event_msg','timestamp':T+5,'payload':{'type':'task_complete','turn_id':'t'}}])
    def link(self, provider, sid='same', name='link', **kw):
        p=self.paseo/'agents'/f'{name}.json';p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(dict(provider=provider,persistence={'provider':provider,'sessionId':sid},**kw)));return p
    def db(self, v2=False):
        self.oc.mkdir(); p=self.oc/'opencode.db';c=sqlite3.connect(p)
        if v2:
            c.executescript('CREATE TABLE session_v2(id TEXT,parent_id TEXT,title TEXT,version TEXT); CREATE TABLE session_message(id TEXT,session_id TEXT,type TEXT,seq INTEGER,time_created INTEGER,time_updated INTEGER,data TEXT);')
            c.execute("INSERT INTO session_v2 VALUES('same',NULL,'Demo','2.0.10')")
        else:
            c.executescript('CREATE TABLE session(id TEXT,parent_id TEXT,title TEXT,version TEXT); CREATE TABLE message(id TEXT,session_id TEXT,time_created INTEGER,data TEXT); CREATE TABLE part(id TEXT,session_id TEXT,message_id TEXT,time_created INTEGER,data TEXT);')
            c.execute("INSERT INTO session VALUES('same',NULL,'Demo','1.19.4')")
        return p,c
    def octokens(self):return {'input':10,'output':20,'reasoning':5,'cache':{'read':6,'write':4}}
    def test_orca_native_handles_and_router_are_not_extra_ledgers(self):
        orca = self.root / 'orca'
        orca.mkdir()
        self.index.orca_home = orca
        self.codex_log()
        self.codex_log('child', parent='same')
        rows = [self.cuser('u'), self.cassistant()]
        self.write(self.claude/'projects'/'p'/'same.jsonl', rows)
        self.write(self.root/'orca-claude'/'router'/'r'/'projects'/'p'/'same.jsonl', rows)
        db = orca/'agent-session-domain.db'
        with closing(sqlite3.connect(db)) as conn:
            conn.execute('CREATE TABLE agent_session_records (record_json TEXT)')
            handle = dict(provider='codex', threadId='same')
            obj = dict(provider='codex', providerHandleChain=[dict(handle=handle)], body=SECRET)
            conn.execute('INSERT INTO agent_session_records VALUES (?)', (json.dumps(obj),))
            conn.commit()
        data = self.snapshot(origin='orca')
        self.assertEqual(data['summary']['total_tokens'], 50)
        self.assertEqual(self.snapshot(origin='other')['summary']['total_tokens'], 0)
        self.assertEqual(self.snapshot(provider='claude')['summary']['total_tokens'], 30)
        self.assertNotIn(SECRET, json.dumps(data))
        for kind in ('daily', 'turns', 'sessions'):
            exported = export_csv(data, kind).decode('utf-8-sig')
            self.assertIn('会话来源筛选', exported)
            self.assertIn('orca', exported)
            self.assertNotIn(SECRET, exported)
        db.write_bytes(b'invalid')
        self.assertEqual(self.snapshot(origin='orca')['summary']['total_tokens'], 30)
        self.assertTrue(any('Orca' in s for s in self.index.scan_warnings))
        self.assertEqual(self.snapshot()['summary']['total_tokens'], 50)

    def test_gemini_migration_and_antigravity_mirrors(self):
        self.index.gemini_home = self.root/'gemini'
        self.index.orca_home = self.root/'orca'
        chat = self.index.gemini_home/'tmp'/'project'/'chats'/'session-example.jsonl'
        user = dict(type='user', id='u', timestamp=T, content=SECRET)
        reply = dict(type='gemini', id='g', timestamp=T+5, model='gemini-test', content=SECRET,
                     tokens=dict(input=10, output=7, thoughts=3, cached=4, total=20))
        self.write(chat, [dict(sessionId='same'), user, reply])
        chat.with_suffix('.json').write_text(json.dumps(dict(sessionId='old', messages=[user,reply])))
        step = dict(type='PLANNER_RESPONSE', status='DONE', step_index=1, created_at=T+5,
                    input_tokens=4, output_tokens=3, cache_read_tokens=2, model='gemini-test', body=SECRET)
        for base in (self.index.gemini_home/'antigravity', self.index.orca_home/'agy-sessions'/'a'):
            logs = base/'brain'/'same'/'.system_generated'/'logs'
            self.write(logs/'transcript.jsonl', [step])
            self.write(logs/'transcript_full.jsonl', [step])
            self.write(logs/'chunks'/'part.jsonl', [step])
        data = self.snapshot(model='gemini-test')
        self.assertEqual(data['summary']['total_tokens'], 29)
        self.assertEqual(data['source']['providers']['gemini']['files'], 1)
        self.assertEqual(self.snapshot(provider='gemini')['summary']['average_turn_tps'], 2)
        self.assertEqual(self.snapshot(provider='antigravity', origin='orca')['summary']['total_tokens'], 9)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertNotIn(SECRET, json.dumps(list(self.index.cache.values())))
        self.assertFalse(self.index.live_snapshot(now=NOW, provider='gemini')['threads'])
        chat.unlink()
        self.assertEqual(self.snapshot(provider='gemini')['sessions'][0]['id'], 'gemini:old')

    def test_codex_client_sources_and_filter_totals(self):
        # Desktop, TUI, and several app-server clients all emit source=vscode.
        cases = [
            ('vscode', 'Codex Desktop', 'desktop'),
            ('vscode', 'codex-tui', 'cli'),
            ('vscode', 'codex_vscode', 'vscode'),
            ('vscode', 'orca_desktop', 'orca'),
            ('vscode', 'codex_cli_rs', 'other'),
            ('vscode', None, 'other'),
            ('cli', 'codex_cli_rs', 'cli'),
            ('exec', 'codex_exec', 'exec'),
            ('exec', None, 'exec'),
            (None, SECRET, 'other'),
            (None, [SECRET], 'other'),
        ]
        expected = {}
        for i, (source, originator, origin) in enumerate(cases):
            sid = f'client-{i}'
            self.codex_log(sid, source=source, originator=originator)
            expected[sid] = origin
        all_data = self.snapshot()
        self.assertEqual({r['id']: r['origin'] for r in all_data['threads']}, expected)
        self.assertNotIn(SECRET, json.dumps(all_data))
        self.assertNotIn(SECRET, json.dumps(list(self.index.cache.values())))
        for origin in set(expected.values()):
            with self.subTest(origin=origin):
                data = self.snapshot(origin=origin)
                total = 10 * list(expected.values()).count(origin)
                self.assertEqual(data['summary']['total_tokens'], total)
                self.assertEqual(data['summary']['today_tokens'], total)
                self.assertEqual(data['summary']['today_all_tokens'], len(cases) * 10)
                self.assertEqual({r['origin'] for r in data['sessions']}, {origin})
                self.assertEqual({t['origin'] for r in data['sessions'] for t in r['turns']}, {origin})
        for kind in ('sessions', 'turns', 'daily'):
            csv_rows = csv.DictReader(io.StringIO(export_csv(self.snapshot(origin='desktop'), kind).decode('utf-8-sig')))
            row, = csv_rows
            self.assertEqual(row['会话来源筛选'], 'desktop')
            if kind != 'daily':
                self.assertEqual(row['会话来源'], 'desktop')

    def test_client_database_fallback_and_precedence(self):
        self.codex_log('editor', source='vscode')
        self.codex_log('app', originator='Codex Desktop', source='vscode')
        self.codex_log('script')
        self.codex_log('unknown')
        with closing(sqlite3.connect(self.codex/'state_5.sqlite')) as db:
            db.execute('CREATE TABLE threads(id TEXT, source TEXT, originator TEXT)')
            db.executemany('INSERT INTO threads VALUES (?,?,?)', [
                ('editor', 'vscode', 'codex_vscode'), ('app', 'vscode', 'codex_vscode'),
                ('script', 'exec', None), ('unknown', 'vscode', SECRET)])
            db.commit()
        data = self.snapshot()
        self.assertEqual({t['id']:t['origin'] for t in data['threads']},
                         {'editor':'vscode', 'app':'desktop', 'script':'exec', 'unknown':'other'})
        self.assertNotIn(SECRET, json.dumps(self.index.metadata()))
        self.assertNotIn(SECRET, json.dumps(data))

    def test_client_parent_and_link_priority_in_live_and_history(self):
        self.codex_log('parent', source='vscode', originator='Codex Desktop')
        path = self.codex_log('child', parent='parent', source={'subagent':{}}, originator='codex_exec')
        with path.open('a') as stream:
            stream.write(json.dumps({'type':'event_msg', 'timestamp':T+20,
                                     'payload':{'type':'task_started', 'turn_id':'live'}})+'\n')
        def check(origin):
            snapshot = self.snapshot(origin=origin)
            self.assertEqual(snapshot['summary']['total_tokens'], 20)
            self.assertEqual(snapshot['sessions'][0]['origin'], origin)
            live = self.index.live_snapshot(now=datetime.fromtimestamp(T+30, timezone.utc), origin=origin)
            thread, = live['threads']
            self.assertEqual((thread['thread_id'], thread['origin']), ('child', origin))
            self.assertFalse(self.index.live_snapshot(now=datetime.fromtimestamp(T+30, timezone.utc),
                                                      origin='exec')['threads'])
        check('desktop')
        self.link('codex', 'parent')
        check('paseo')
        self.assertEqual(self.snapshot(origin='desktop')['summary']['total_tokens'], 0)

    def test_provider_collision_filters_and_csv(self):
        self.codex_log(); self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant()]);self.link('claude')
        data=self.snapshot(); self.assertEqual(data['summary']['total_tokens'],40)
        self.assertEqual({r['id'] for r in data['sessions']},{'same','claude:same'})
        self.assertEqual(self.snapshot(provider='claude',origin='paseo')['summary']['total_tokens'],30)
        self.assertEqual(self.snapshot(provider='codex',origin='paseo')['summary']['total_tokens'],0)
        self.assertEqual(self.snapshot(origin='other')['summary']['total_tokens'],10)
        for kind in ('sessions','daily','turns'):
            rows=list(csv.reader(io.StringIO(export_csv(self.snapshot(provider='claude',origin='paseo'),kind).decode('utf-8-sig'))))
            self.assertIn('代理工具筛选',rows[0]); self.assertIn('Paseo关联筛选',rows[0]); self.assertEqual(rows[1][-2:],['claude','paseo'])
        self.assertNotIn(SECRET,json.dumps(data)); self.assertNotIn(SECRET,json.dumps(list(self.index.cache.values())))
    def test_paseo_title_rename_and_fallback_across_views(self):
        root = self.codex_log()
        child = self.codex_log('child', parent='same')
        for path, sid in ((root, 'same'), (child, 'child')):
            with path.open('a') as stream:
                stream.write(json.dumps({'type':'event_msg','timestamp':T+20,'payload':{'type':'task_started','turn_id':'live'}})+'\n')
                stream.write(json.dumps({'type':'token_usage_record','timestamp':T+25,'payload':{'thread_id':sid,'response_id':'live-'+sid,'turn_id':'live','model':'model-x','usage':{'input_tokens':1,'output_tokens':2}}})+'\n')
        with closing(sqlite3.connect(self.codex/'state_1.sqlite')) as conn, conn:
            conn.execute('CREATE TABLE threads(id TEXT, title TEXT, agent_nickname TEXT, first_user_message TEXT)')
            conn.execute('INSERT INTO threads VALUES(?,?,?,?)', ('same', 'Native old', None, SECRET))
        (self.codex/'session_index.jsonl').write_text(json.dumps({'id':'same','thread_name':'Index old','updated_at':T})+'\n')
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant()])
        link = self.link('codex', title='Paseo old', workspaceId='w1', content=SECRET)
        registry = self.paseo/'projects'/'workspaces.json'
        registry.parent.mkdir(parents=True)
        def workspace(title):
            registry.write_text(json.dumps([{'workspaceId':'w1','title':title,'displayName':SECRET}]))
        workspace('Workspace old')
        old = self.snapshot()
        before = root.stat()
        def check(title, origin):
            data = self.snapshot()
            session = next(r for r in data['sessions'] if r['id'] == 'same')
            thread = next(r for r in data['threads'] if r['id'] == 'same')
            self.assertEqual((session['title'], thread['title']), (title, title))
            self.assertEqual(next(r for r in data['threads'] if r['id'] == 'claude:same')['origin'], 'other')
            live = self.index.live_snapshot(now=datetime.fromtimestamp(T+30,timezone.utc), provider='codex')
            live_rows = {r['thread_id']:r for r in live['threads']}
            self.assertEqual(live_rows['same']['title'], title)
            self.assertEqual(live_rows['child']['root_title'], title)
            self.assertEqual(live_rows['same']['origin'], origin)
            for kind in ('sessions', 'turns'):
                text = export_csv(data,kind).decode('utf-8-sig')
                self.assertIn(title, text)
                self.assertNotIn(SECRET, text)
            self.assertNotIn(SECRET, json.dumps(data))
            self.assertEqual(data['summary'], old['summary'])
            return data
        check('Workspace old · Paseo old', 'paseo')
        link_before = link.read_bytes()
        workspace('Workspace renamed')
        renamed = check('Workspace renamed · Paseo old', 'paseo')
        self.assertEqual(link.read_bytes(), link_before)
        workspace('')
        check('Paseo old', 'paseo')
        self.link('codex', title='Paseo renamed')
        check('Paseo renamed', 'paseo')
        self.assertEqual((root.stat().st_size, root.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))
        self.assertEqual(renamed['summary']['total_tokens'], old['summary']['total_tokens'])
        self.link('codex', title='   ')
        check('Index old', 'paseo')
        link.unlink()
        check('Index old', 'other')

    def test_paseo_workspace_mapping_and_invalid_registry(self):
        self.link('codex', sid='one', name='one', title='Agent one', workspaceId='w1')
        self.link('codex', sid='two', name='two', title='Agent two', workspaceId='w1')
        self.link('codex', sid='three', name='three', title='Same', workspaceId='w2')
        self.link('codex', sid='four', name='four', workspaceId='w2')
        self.link('codex', sid='five', name='five', title='No workspace')
        registry = self.paseo/'projects'/'workspaces.json'
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps([{'workspaceId':'w1','title':'First','cwd':SECRET},
            {'workspaceId':'w2','title':'Same','displayName':SECRET}]))
        links, warnings = paseo_links(self.paseo)
        self.assertFalse(warnings)
        self.assertEqual([links[('codex', sid)]['title'] for sid in ('one','two','three','four','five')],
                         ['First · Agent one','First · Agent two','Same','Same','No workspace'])
        self.assertNotIn(SECRET, json.dumps(list(links.values())))
        registry.write_text(json.dumps([{'workspaceId':'w1','title':'W' * 200}]))
        links, _ = paseo_links(self.paseo)
        self.assertEqual(len(links[('codex','one')]['title']), 120)
        self.assertTrue(links[('codex','one')]['title'].endswith(' · Agent one'))
        self.assertNotEqual(links[('codex','one')]['title'], links[('codex','two')]['title'])
        for invalid in ('{', '{}'):
            registry.write_text(invalid)
            links, warnings = paseo_links(self.paseo)
            self.assertTrue(warnings)
            self.assertEqual(links[('codex','one')]['title'], 'Agent one')
            self.assertEqual(len(links), 5)
        registry.unlink()
        links, warnings = paseo_links(self.paseo)
        self.assertFalse(warnings)
        self.assertEqual(links[('codex','one')]['title'], 'Agent one')

    def test_paseo_multilevel_real_parent_and_independent_fork(self):
        self.codex_log();self.codex_log('child',source={'subagent':{'thread_spawn':{'parent_thread_id':'same'}}},root='child');self.codex_log('grand','child');self.link('codex')
        self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],3)
        p=self.codex_log('fork');text=p.read_text().replace('"id": "fork"','"id": "fork", "forked_from_id": "same"');p.write_text(text)
        self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],3)
        self.assertEqual(self.snapshot(origin='other')['summary']['thread_count'],1)
    def test_paseo_update_delete_malformed_conflict(self):
        self.codex_log();p=self.link('codex');self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],1)
        p.write_text('{');self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],0);self.assertTrue(self.snapshot()['source']['warnings'])
        p.write_text(json.dumps({'provider':'codex','persistence':{'provider':'claude','sessionId':'same'}}));self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],0)
        self.link('codex');self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],1)
        p.unlink();self.assertEqual(self.snapshot(origin='paseo')['summary']['thread_count'],0)
    def test_glm_model_keeps_native_provider(self):
        assistant = self.cassistant(); assistant["message"]["model"] = "glm-4.7"
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),assistant])
        p,c=self.db(); tokens=self.octokens()
        c.execute("INSERT INTO message VALUES(?,?,?,?)", ('m','same',int(T*1000),json.dumps({'role':'assistant','modelID':'glm-4.7','tokens':tokens,'time':{'completed':int((T+10)*1000)}})))
        c.commit(); c.close()
        d=self.snapshot(model='glm-4.7'); self.assertEqual({r['provider'] for r in d['threads']},{'claude','opencode'})
        self.assertEqual(self.snapshot(provider='zcode',model='glm-4.7')['summary']['total_tokens'],0)
    def test_claude_last_snapshot_and_cache_semantics(self):
        rows=[self.cuser('u'), self.cassistant(tokens={'input_tokens':30,'output_tokens':90}), self.cassistant(dt=11,tokens={'input_tokens':10,'output_tokens':20,'cache_creation_input_tokens':4,'cache_creation':{'ephemeral_5m_input_tokens':4},'cache_read_input_tokens':6,'output_tokens_details':{'thinking_tokens':3}})]
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows);s=self.snapshot()['summary']
        self.assertEqual((s['input_tokens'],s['output_tokens'],s['cached_input_tokens'],s['reasoning_output_tokens']),(20,20,6,3));self.assertEqual(s['request_count'],1);self.assertEqual(s['speed_samples'],1);self.assertEqual(s['reasoning_coverage'],'full')
    def test_claude_tool_loop_and_missing_thinking(self):
        rows=[self.cuser('u'),self.cassistant('m1',stop='tool_use'),self.cuser('tool',dt=12,content=[{'type':'tool_result','content':SECRET}]),self.cassistant('m2',dt=20)]
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows);s=self.snapshot()['summary']
        self.assertEqual(s['speed_samples'],1);self.assertEqual(s['speed_output_tokens'],40);self.assertEqual(s['reasoning_coverage'],'none');self.assertEqual(s['average_turn_tps'],2)
    def test_claude_orphan_does_not_invent_speed(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cassistant()]);s=self.snapshot()['summary'];self.assertEqual(s['request_count'],1);self.assertEqual(s['speed_samples'],0)
    def test_claude_new_human_cannot_close_with_old_duplicate(self):
        rows=[self.cuser('u'),self.cassistant(),self.cuser('new',dt=30),self.cassistant(dt=35),self.cassistant('m2',dt=40)]
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows);s=self.snapshot()['summary'];self.assertEqual(s['speed_samples'],2);self.assertEqual(s['speed_output_tokens'],40);self.assertEqual(s['active_seconds'],20)
    def test_claude_context_input_follows_selected_message_snapshots(self):
        rows=[self.cuser('old'),self.cassistant('m1',tokens={'input_tokens':9000,'output_tokens':20}),
              self.cuser('new',dt=30),self.cassistant('m1',dt=35,tokens={'output_tokens':20}),
              self.cassistant('m2',dt=40,tokens={'input_tokens':10000,'output_tokens':20})]
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows)
        f=self.snapshot(provider='claude')['speed_factors']; self.assertEqual((f['eligible_samples'],f['context_unknown_samples']),(2,0))
        self.assertEqual(f['groups'][0]['context'][0]['samples'],2)
        rows=[self.cuser('old'),self.cassistant('m1',stop='tool_use'),self.cassistant('m2',dt=20,tokens={'input_tokens':9000,'output_tokens':20})]
        del rows[1]['message']['usage']
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows)
        f=self.snapshot(provider='claude')['speed_factors']; self.assertEqual((f['eligible_samples'],f['context_unknown_samples']),(1,1))
        self.assertEqual(f['groups'][0]['context_known_samples'],0)
        # A later valid snapshot for the same message replaces an incomplete one.
        rows.insert(2,self.cassistant('m1',dt=15,stop='tool_use',tokens={'input_tokens':8000,'output_tokens':10}))
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows)
        f=self.snapshot(provider='claude')['speed_factors']; self.assertEqual(f['context_unknown_samples'],0)

    def test_claude_missing_message_replay_preserves_first_turn_ownership(self):
        missing=self.cassistant('m1',dt=5,stop='tool_use'); del missing['message']['usage']
        replay=self.cassistant('m1',dt=35,stop='tool_use'); del replay['message']['usage']
        rows=[self.cuser('old'),self.cassistant('a',dt=3,stop='tool_use',tokens={'input_tokens':9000,'output_tokens':10}),
              missing,self.cassistant('b',dt=10,tokens={'input_tokens':10000,'output_tokens':10}),
              self.cuser('new',dt=30),replay,self.cassistant('c',dt=40,tokens={'input_tokens':64000,'output_tokens':10})]
        self.write(self.claude/'projects'/'p'/'same.jsonl',rows)
        f=self.snapshot(provider='claude')['speed_factors']; g=f['groups'][0]
        self.assertEqual((f['eligible_samples'],f['context_unknown_samples'],g['context_known_samples']),(2,1,1))
        self.assertEqual([row['samples'] for row in g['context']],[0,1,0,0])

    def test_claude_late_usage_cannot_close_the_next_turn(self):
        missing = self.cassistant('m1', dt=5, stop='tool_use')
        del missing['message']['usage']
        self.write(self.claude/'projects'/'p'/'same.jsonl', [
            self.cuser('old'), missing, self.cassistant('m2', dt=10),
            self.cuser('new', dt=30), self.cassistant('m1', dt=35)])
        data = self.snapshot()
        completed, = data['sessions'][0]['turns']
        self.assertEqual((completed['id'], completed['output_tokens']), ('old', 40))
        live, = self.index.live_snapshot(now=datetime.fromtimestamp(T+40, timezone.utc))['threads']
        self.assertEqual((live['turn_id'], live['request_count']), ('new', 0))

    def test_opencode_empty_step_does_not_mask_completed_message(self):
        _, c = self.db()
        self.addCleanup(c.close)
        zero = {'input': 0, 'output': 0, 'reasoning': 0, 'cache': {'read': 0, 'write': 0}}
        c.execute('INSERT INTO part VALUES(?,?,?,?,?)', ('p', 'same', 'm', T*1000,
                  json.dumps({'type': 'step-finish', 'tokens': zero})))
        c.execute('INSERT INTO message VALUES(?,?,?,?)', ('m', 'same', T*1000, json.dumps({
            'role': 'assistant', 'modelID': 'example', 'time': {'completed': T*1000}, 'tokens': self.octokens()})))
        c.commit()
        data = self.snapshot(provider='opencode', model='example')
        self.assertEqual((data['summary']['total_tokens'], data['summary']['request_count']), (45, 1))

    def test_claude_subagent_parent_and_coverage(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(tokens={'input_tokens':1,'output_tokens':2,'output_tokens_details':{'thinking_tokens':0}})])
        self.write(self.claude/'projects'/'p'/'same'/'subagents'/'agent-child.jsonl',[self.cuser('u',agentId='child'),self.cassistant(agentId='child')]);self.link('claude')
        d=self.snapshot(origin='paseo');self.assertEqual(d['summary']['session_count'],1);self.assertEqual(d['summary']['thread_count'],2);self.assertEqual(d['summary']['reasoning_coverage'],'partial');self.assertIn('claude:same:agent:child',{r['id'] for r in d['threads']})
    def test_opencode_v1_steps_preferred_fallback_and_old(self):
        p,c=self.db();u=self.octokens()
        c.execute('INSERT INTO message VALUES(?,?,?,?)',('m1','same',T*1000,json.dumps({'role':'assistant','modelID':'o-model','time':{'completed':T*1000},'tokens':u,'content':SECRET})))
        for i in range(2):c.execute('INSERT INTO part VALUES(?,?,?,?,?)',(f'p{i}','same','m1',(T+i)*1000,json.dumps({'type':'step-finish','tokens':u,'text':SECRET})))
        c.execute('INSERT INTO message VALUES(?,?,?,?)',('m2','same',(T+3)*1000,json.dumps({'role':'assistant','modelID':'o-model','time':{'completed':T*1000},'tokens':u})));c.commit();c.close()
        s=self.snapshot(provider='opencode')['summary'];self.assertEqual(s['request_count'],3);self.assertEqual(s['total_tokens'],135);self.assertEqual(s['speed_samples'],0);self.assertEqual(s['reasoning_output_tokens'],15)
        c=sqlite3.connect(p);c.execute("UPDATE session SET version='1.2.0'");c.commit();c.close();self.assertEqual(self.snapshot(provider='opencode')['summary']['total_tokens'],0)
    def test_opencode_v2_idle_boundaries_and_no_live_claim(self):
        p,c=self.db(True)
        rows=[('user',0,{}),('assistant',1,{'tokens':self.octokens(),'model':{'id':'o-model'}}),('user',2,{}),('assistant',3,{'tokens':self.octokens(),'model':{'id':'o-model'}}),('idle',4,{'outcome':'succeeded'}),('user',5,{}),('assistant',6,{'tokens':self.octokens(),'model':{'id':'o-model'}})]
        for typ,seq,d in rows:
            d['time']={'created':(T+seq)*1000,'streamed':(T+seq)*1000}
            c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(str(seq),'same',typ,seq,(T+seq)*1000,(T+seq)*1000,json.dumps(d)))
        c.commit();c.close();s=self.snapshot(provider='opencode')['summary'];self.assertEqual(s['request_count'],3);self.assertEqual(s['speed_samples'],1);self.assertEqual(s['speed_output_tokens'],50);self.assertEqual(s['active_seconds'],4)
        self.index.last_scan=0;self.assertEqual(self.index.live_snapshot(provider='opencode',now=NOW)['threads'],[])
    def test_bad_database_and_schema_do_not_break_codex(self):
        self.codex_log();self.oc.mkdir();p=self.oc/'opencode.db';p.write_bytes(b'invalid')
        self.assertEqual(self.snapshot()['summary']['total_tokens'],10);self.assertTrue(self.snapshot()['source']['warnings'])
        p.unlink();c=sqlite3.connect(p);c.execute('CREATE TABLE unknown(x)');c.close();self.assertEqual(self.snapshot()['summary']['total_tokens'],10)
    def test_live_filters_are_consistent(self):
        self.codex_log();self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(stop='tool_use')]);self.link('claude');self.index.last_scan=0
        d=self.index.live_snapshot(now=datetime.fromtimestamp(T+30,timezone.utc),provider='claude',origin='paseo');self.assertEqual(d['active_count'],1);self.assertEqual(d['threads'][0]['provider'],'claude');self.assertEqual(d['threads'][0]['origin'],'paseo');self.assertEqual(d['filters']['provider'],'claude')
    def test_invalid_filters(self):
        for kw in ({'provider':'bad'},{'origin':'bad'}):
            with self.assertRaises(ValueError):self.snapshot(**kw)
            with self.assertRaises(ValueError):self.index.live_snapshot(**kw)

    def test_claude_nonfinite_row_does_not_erase_valid_rows(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),self.cassistant('bad',tokens={'input_tokens':float('nan'),'output_tokens':3})])
        d=self.snapshot();self.assertEqual(d['summary']['total_tokens'],30);self.assertTrue(d['source']['warnings'])
    def test_opencode_bad_json_row_retains_valid_usage_and_model(self):
        p,c=self.db();c.execute('INSERT INTO message VALUES(?,?,?,?)',('m','same',T*1000,json.dumps({'role':'assistant','modelID':'o-model','time':{'completed':T*1000},'tokens':self.octokens()})))
        c.execute('INSERT INTO part VALUES(?,?,?,?,?)',('bad','same','m',T*1000,'{'))
        c.execute('INSERT INTO message VALUES(?,?,?,?)',('bad','same',T*1000,'{'));c.commit();c.close()
        d=self.snapshot(provider='opencode',model='o-model');self.assertEqual(d['summary']['total_tokens'],45);self.assertTrue(d['source']['warnings'])
    def test_opencode_v2_completed_date_and_complete_turn_output(self):
        p,c=self.db(True);midnight=datetime(2026,10,26,tzinfo=timezone.utc).timestamp()
        for seq,typ,ts,data in [(0,'user',midnight-10,{}),(1,'assistant',midnight-5,{'tokens':self.octokens(),'model':{'id':'o-model'},'time':{'created':(midnight-5)*1000,'streamed':(midnight+2)*1000}}),(2,'idle',midnight+5,{'outcome':'succeeded'})]:
            c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(str(seq),'same',typ,seq,ts*1000,ts*1000,json.dumps(data)))
        c.commit();c.close();d=self.snapshot(days='custom',start='2026-10-26',end='2026-10-26',provider='opencode')
        self.assertEqual(d['summary']['total_tokens'],45);self.assertEqual(d['summary']['speed_output_tokens'],25);self.assertEqual(d['summary']['active_seconds'],15);self.assertEqual(d['summary']['today_tokens'],45)
    def test_claude_broken_tail_recovers_and_deleted_log_disappears(self):
        p=self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u')]);p.write_text(p.read_text()+json.dumps(self.cassistant()))
        self.assertEqual(self.snapshot()['summary']['request_count'],0)
        p.write_text(p.read_text()+'\n');self.assertEqual(self.snapshot()['summary']['request_count'],1)
        p.unlink();self.assertEqual(self.snapshot()['summary']['request_count'],0)
    def test_paseo_duplicate_records_do_not_duplicate_usage(self):
        self.codex_log();self.link('codex',name='one');self.link('codex',name='two')
        self.assertEqual(self.snapshot(origin='paseo')['summary']['total_tokens'],10)
    def test_claude_is_meta_tool_only_and_compact_do_not_start_turns(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('meta',isMeta=True),self.cuser('compact',isCompactSummary=True),self.cuser('tools',content=[{'type':'tool_result','content':SECRET}]),self.cassistant()])
        d=self.snapshot();self.assertEqual(d['summary']['speed_samples'],0);self.assertEqual(d['summary']['request_count'],1)

    def test_claude_invalid_final_snapshot_preserves_last_valid(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),self.cassistant(dt=11,tokens={'input_tokens':'invalid','output_tokens':None})])
        d=self.snapshot();self.assertEqual(d['summary']['total_tokens'],30);self.assertEqual(d['summary']['active_seconds'],10);self.assertTrue(d['source']['warnings'])
    def test_claude_final_snapshot_updates_one_completion(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),self.cassistant(dt=11,tokens={'input_tokens':10,'output_tokens':22})])
        s=self.snapshot()['summary'];self.assertEqual(s['speed_samples'],1);self.assertEqual(s['active_seconds'],11);self.assertEqual(s['speed_output_tokens'],22)
    def test_claude_old_message_replay_preserves_event_date(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),self.cuser('new',dt=30),self.cassistant(dt=90000)])
        d=self.snapshot();self.assertEqual(d['summary']['total_tokens'],30);self.assertEqual(d['summary']['speed_samples'],1)

    def test_untimed_claude_metadata_is_not_a_corrupt_usage_record(self):
        rows = [dict(type=kind, sessionId="same", body=SECRET)
                for kind in ("last-prompt", "atis-latch", "cost-state")]
        path = self.write(self.claude/"projects"/"p"/"same.jsonl",
                          [self.cuser("u"), *rows, self.cassistant()])
        rec = parse_claude(path)
        self.assertEqual(rec["malformed"], 0)
        self.assertNotIn(SECRET, json.dumps(rec))
        data = self.snapshot()
        self.assertEqual(data["summary"]["total_tokens"], 30)
        self.assertEqual(data["summary"]["average_turn_tps"], 2)
        self.assertEqual(data["source"]["warnings"], [])

    def test_bad_timestamp_isolated_and_warned(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),{**self.cassistant('bad'),'timestamp':-1e100}])
        d=self.snapshot();self.assertEqual(d['summary']['total_tokens'],30);self.assertTrue(d['source']['warnings'])
    def test_opencode_wrong_json_shape_does_not_erase_valid_usage(self):
        p,c=self.db(True)
        for seq,tokens in enumerate([self.octokens(),42,'invalid']):
            data={'tokens':tokens,'model':{'id':'o-model'} if seq==0 else 'broken','time':{'streamed':T*1000}}
            c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(str(seq),'same','assistant',seq,T*1000,T*1000,json.dumps(data)))
        c.commit();c.close();d=self.snapshot(provider='opencode');self.assertEqual(d['summary']['total_tokens'],45);self.assertTrue(d['source']['warnings'])
    def test_none_reasoning_csv_is_blank_with_coverage(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant()]);d=self.snapshot()
        row=next(csv.DictReader(io.StringIO(export_csv(d).decode('utf-8-sig'))));self.assertEqual(row['推理输出Token'],'');self.assertEqual(row['推理记录完整性'],'none')

    def test_independent_fork_copied_parent_ledger_cannot_inherit_paseo(self):
        main=self.codex_log();fork=self.codex_log('fork',root='fork');rows=[json.loads(line) for line in fork.read_text().splitlines()]
        rows[0]['payload']['forked_from_id']='same';copied=json.loads(main.read_text().splitlines()[2]);copied['payload']['session_id']='same';rows.insert(1,copied)
        self.write(fork,rows);self.link('codex');d=self.snapshot(origin='paseo');self.assertEqual(d['summary']['thread_count'],1)
        self.assertEqual(self.snapshot(origin='other')['threads'][0]['id'],'fork')
    def test_mixed_group_origin_stable_and_filter_specific(self):
        self.codex_log();self.codex_log('child',parent='same');self.link('codex','child')
        d=self.snapshot();self.assertEqual(d['sessions'][0]['origin'],'mixed');self.assertEqual(d['sessions'][0]['origins'],['other','paseo'])
        self.index.cache=dict(reversed(list(self.index.cache.items())));self.assertEqual(self.snapshot()['sessions'][0]['origin'],'mixed')
        self.assertEqual(self.snapshot(origin='paseo')['sessions'][0]['origin'],'paseo');self.assertEqual(self.snapshot(origin='other')['sessions'][0]['origin'],'other')

    def test_huge_integer_usage_does_not_erase_valid_claude(self):
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),self.cassistant('bad',tokens={'input_tokens':10**500,'output_tokens':1})])
        d=self.snapshot();self.assertEqual(d['summary']['total_tokens'],30);self.assertTrue(d['source']['warnings'])
    def test_v1_v2_projection_coexistence_and_broken_other_schema(self):
        p,c=self.db(True);c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',('v2','same','assistant',1,T*1000,T*1000,json.dumps({'model':{'id':'o'},'tokens':self.octokens(),'time':{'streamed':T*1000}})))
        c.executescript('CREATE TABLE session(id TEXT,parent_id TEXT,title TEXT,version TEXT);CREATE TABLE message(id TEXT,session_id TEXT,time_created INTEGER,data TEXT);CREATE TABLE part(id TEXT,session_id TEXT,message_id TEXT,time_created INTEGER,data TEXT);')
        c.execute("INSERT INTO session VALUES('same',NULL,'projection','1.19.4')");c.execute('INSERT INTO message VALUES(?,?,?,?)',('v1','same',T*1000,json.dumps({'role':'assistant','modelID':'o','tokens':self.octokens(),'time':{'completed':T*1000}})))
        c.commit();c.close();self.assertEqual(self.snapshot(provider='opencode')['summary']['total_tokens'],45)
        c=sqlite3.connect(p);c.execute('ALTER TABLE part RENAME TO old_part');c.execute('CREATE TABLE part(wrong TEXT)');c.commit();c.close();self.assertEqual(self.snapshot(provider='opencode')['summary']['total_tokens'],45)

    def test_claude_invalid_identifier_and_model_shapes_are_isolated(self):
        invalid=self.cassistant();invalid['message']['id']=[]
        model=self.cassistant('model');model['message']['model']={}
        self.write(self.claude/'projects'/'p'/'same.jsonl',[self.cuser('u'),self.cassistant(),invalid,model])
        d=self.snapshot();self.assertEqual(d['summary']['total_tokens'],60);self.assertTrue(d['source']['warnings'])

    def test_v2_messages_require_v2_session_not_v1_projection(self):
        p,c=self.db(True);c.executescript('CREATE TABLE session(id TEXT,parent_id TEXT,title TEXT,version TEXT);CREATE TABLE message(id TEXT,session_id TEXT,time_created INTEGER,data TEXT);CREATE TABLE part(id TEXT,session_id TEXT,message_id TEXT,time_created INTEGER,data TEXT);')
        c.execute("INSERT INTO session VALUES('old',NULL,'projection','1.2.0')")
        for sid in ('same','old'):
            c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(sid,sid,'assistant',1,T*1000,T*1000,json.dumps({'tokens':self.octokens(),'model':{'id':'o'},'time':{'streamed':T*1000}})))
        c.commit();c.close();d=self.snapshot(provider='opencode');self.assertEqual(d['summary']['total_tokens'],45);self.assertEqual({r['id'] for r in d['threads']},{'opencode:same'})

    def test_live_known_reasoning_includes_measured_token_sum(self):
        path=self.codex_log();rows=[json.loads(line) for line in path.read_text().splitlines()[:-1]]
        rows[2]['payload']['usage']['reasoning_output_tokens']=4;self.write(path,rows)
        self.index.last_scan=0;d=self.index.live_snapshot(provider='codex',now=datetime.fromtimestamp(T+30,timezone.utc))
        self.assertEqual(d['active_count'],1);self.assertEqual(d['threads'][0]['reasoning_coverage'],'full');self.assertEqual(d['threads'][0]['reasoning_output_tokens'],4)

    def test_v2_terminal_compaction_usage_warns_without_guessing_time(self):
        p,c=self.db(True)
        for seq,status in enumerate(('completed','failed','running')):
            data={'status':status,'tokens':self.octokens(),'time':{'created':T*1000}}
            c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(str(seq),'same','compaction',seq,T*1000,T*1000,json.dumps(data)))
        c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',('no-usage','same','compaction',4,T*1000,T*1000,json.dumps({'status':'completed','time':{'created':T*1000}})))
        c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',('human-token','same','user',5,T*1000,T*1000,json.dumps({'tokens':self.octokens(),'time':{'created':T*1000,'streamed':T*1000}})))
        c.commit();c.close();d=self.snapshot(provider='opencode');self.assertEqual(d['summary']['total_tokens'],0)
        self.assertEqual(sum('压缩请求' in w for w in d['source']['warnings']),1)
        c=sqlite3.connect(p);c.execute("DELETE FROM session_message WHERE id='0'");c.commit();c.close()
        self.assertTrue(any('压缩请求' in w for w in self.snapshot()['source']['warnings']))
        c=sqlite3.connect(p);c.execute("DELETE FROM session_message WHERE id='1'");c.commit();c.close()
        self.assertFalse(any('压缩请求' in w for w in self.snapshot()['source']['warnings']))

    def test_v2_unmeasured_usage_excludes_only_affected_turn_speed(self):
        p,c=self.db(True)
        rows=[('user',{}),('assistant',{'tokens':self.octokens(),'time':{'streamed':T*1000}}),('compaction',{'status':'completed','tokens':self.octokens()}),('idle',{'outcome':'succeeded'}),('user',{}),('assistant',{'tokens':self.octokens(),'time':{'streamed':(T+5)*1000}}),('assistant',{'tokens':self.octokens()}),('idle',{'outcome':'succeeded'}),('user',{}),('assistant',{'tokens':self.octokens(),'time':{'streamed':(T+9)*1000}}),('idle',{'outcome':'succeeded'})]
        for seq,(typ,data) in enumerate(rows):
            c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(str(seq),'same',typ,seq,(T+seq)*1000,(T+seq)*1000,json.dumps(data)))
        c.commit();c.close();d=self.snapshot(provider='opencode');s=d['summary']
        self.assertEqual(s['total_tokens'],135);self.assertEqual(s['speed_samples'],1);self.assertEqual(s['speed_output_tokens'],25);self.assertEqual(s['active_seconds'],2);self.assertEqual(s['average_turn_tps'],12.5)
        self.assertEqual(len(d['sessions'][0]['turns']),1)

    def test_v2_invalid_usage_isolated_to_its_current_turn(self):
        p,c=self.db(True);bad={'input':'invalid'};zero={'input':0,'output':0,'reasoning':0,'cache':{'read':0,'write':0}}
        rows=[('assistant',{'tokens':bad}),('user',{}),('assistant',{'tokens':self.octokens(),'time':{'streamed':(T+2)*1000}}),('assistant',{'tokens':bad}),('idle',{'outcome':'succeeded'}),('user',{}),('assistant',{'tokens':self.octokens(),'time':{'streamed':(T+6)*1000}}),('compaction',{'status':'failed','tokens':bad}),('idle',{'outcome':'succeeded'}),('assistant',{'tokens':bad}),('user',{}),('assistant',{'tokens':zero,'time':{'streamed':(T+11)*1000}}),('user',{'tokens':bad}),('system',{'tokens':bad}),('assistant',{'tokens':self.octokens(),'time':{'streamed':(T+14)*1000}}),('idle',{'outcome':'succeeded'})]
        for seq,(typ,data) in enumerate(rows):c.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?,?)',(str(seq),'same',typ,seq,(T+seq)*1000,(T+seq)*1000,json.dumps(data)))
        c.commit();c.close();d=self.snapshot(provider='opencode');s=d['summary']
        self.assertEqual(s['request_count'],3);self.assertEqual(s['total_tokens'],135);self.assertEqual(s['speed_samples'],1);self.assertEqual(s['speed_output_tokens'],25);self.assertEqual(s['active_seconds'],5);self.assertEqual(s['average_turn_tps'],5)

if __name__=='__main__':unittest.main()
