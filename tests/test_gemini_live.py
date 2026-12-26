"""End-to-end live snapshots with synthetic, local-only sessions."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from test_gemini import META, user, reply
from test_antigravity import T, USER, response, metadata
import sqlite3
from contextlib import closing
from usage import UsageIndex
from server import export_csv


class LiveGeminiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.index = UsageIndex(root/'codex', 'UTC', gemini_home=root/'gemini',
            orca_home=root/'orca', claude_home=root/'claude', paseo_home=root/'paseo',
            opencode_home=root/'opencode', zcode_home=root/'zcode')
        self.chat = root/'gemini/tmp/p/chats/session-live.jsonl'
        self.agy = root/'orca/agy-sessions/a/brain/session/.system_generated/logs/transcript_full.jsonl'

    def write(self, path, *rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
        self.index.last_scan = 0

    def live(self, seconds, **kwargs):
        return self.index.live_snapshot(now=datetime.fromtimestamp(T+seconds, timezone.utc), **kwargs)

    def test_neon_effort_is_one_model_for_live_history_and_exports(self):
        base = 'gemini-4-neon'
        high, xhigh = base + '-high', base + '-xhigh'
        rows = [META, user(ts=T), reply(ts=T+2, model=high, toolCalls=[{'id':'a'}]),
                reply('b',T+4, model=xhigh, toolCalls=[{'id':'b'}])]
        self.write(self.chat, *rows)
        row, = self.live(6, model=high)['threads']
        self.assertEqual(row['models'], [base])
        self.assertFalse(row['mixed_model'])
        self.assertEqual(row['average_tps'], 2)
        self.write(self.chat, *rows, reply('c', T+10, model=xhigh),
                   user('u2', T+11), reply('d', T+31, model=high),
                   user('u3', T+32), reply('e', T+34, model='gemini-4-hydrogen-high'))
        recent = self.live(35, model=base)['recent']
        self.assertEqual([t['model'] for t in recent], [base, base])
        data = self.index.snapshot(days='all', model=xhigh, now=datetime.fromtimestamp(T+35, timezone.utc))
        self.assertEqual(data['filters']['model'], base)
        self.assertEqual(data['filters']['available_models'], [base, 'gemini-4-hydrogen-high'])
        self.assertEqual(data['summary']['total_tokens'], 76)
        self.assertEqual(data['summary']['speed_samples'], 2)
        self.assertEqual(data['summary']['average_turn_tps'], .8)
        self.assertEqual(data['sessions'][0]['models'], [base])
        self.assertEqual(data['speed_trends']['models'][base][0]['speed_samples'], 2)
        self.assertEqual([g['model'] for g in data['speed_factors']['groups']], [base])
        for kind in ('daily','sessions','turns'):
            csv = export_csv(data, kind).decode('utf-8-sig')
            self.assertIn(base, csv)
            self.assertNotIn(high, csv)
            self.assertNotIn(xhigh, csv)

    def test_wait_update_complete_and_expire(self):
        rows = [META, user(ts=T)]
        self.write(self.chat, *rows)
        waiting, = self.live(1)['threads']
        self.assertIsNone(waiting['average_tps'])
        self.assertEqual(waiting['request_count'], 0)
        rows.append(reply(ts=T+5, toolCalls=[{'id': 'a'}]))
        self.write(self.chat, *rows)
        row, = self.live(10, provider='gemini', model='gemini-flash')['threads']
        self.assertEqual((row['average_tps'],row['rolling_tps'],row['reasoning_output_tokens']), (.6,.6,2))
        self.assertEqual(self.live(70)['threads'][0]['rolling_tps'], 0)
        self.assertEqual(self.live(306)['uncertain_count'], 1)
        self.assertIsNone(self.live(306)['threads'][0]['average_tps'])
        self.assertFalse(self.live(86500)['threads'])
        self.write(self.chat, *rows, reply('b', T+15))
        data = self.live(20)
        self.assertEqual(data['active_count'], 0)
        self.assertFalse(data['threads'])
        recent, = data['recent']
        self.assertEqual((recent['average_tps'],recent['output_tokens']), (.8,12))
        self.assertFalse(self.live(20, origin='orca')['recent'])
        self.assertFalse(self.live(20, model='different')['recent'])
        self.assertFalse(self.live(75)['recent'])
        self.assertNotIn('PRIVATE_GEMINI_BODY', json.dumps(data))

    def test_start_timestamp_counts_until_the_sixty_second_boundary(self):
        self.write(self.chat, META, user(ts=T), reply(ts=T, toolCalls=[{'id':'a'}]))
        row, = self.live(10)['threads']
        self.assertEqual((row['average_tps'], row['rolling_tps']), (.6, .6))
        self.assertEqual(self.live(60)['threads'][0]['rolling_tps'], 0)

    def test_missing_tool_usage_does_not_create_a_partial_speed_sample(self):
        rows = [META, user(ts=T), reply(ts=T+5, tokens=None, content='', toolCalls=[{'id':'a'}])]
        self.write(self.chat, *rows)
        self.assertIsNone(self.live(6)['threads'][0]['average_tps'])
        rows.append(reply('b', T+10))
        self.write(self.chat, *rows)
        self.assertFalse(self.live(12)['recent'])
        data = self.index.snapshot(days='all', now=datetime.fromtimestamp(T+12, timezone.utc))
        self.assertEqual(data['summary']['output_tokens'], 6)
        self.assertEqual(data['summary']['speed_samples'], 0)
        # A later snapshot with the missing usage repairs the same exchange.
        self.write(self.chat, *rows, reply(ts=T+5, toolCalls=[{'id':'a'}]))
        self.assertEqual(self.live(12)['recent'][0]['average_tps'], 1.2)

    def test_uncertain_antigravity_window_is_not_zero(self):
        self.write(self.agy, USER, response(1, tool_calls=['tool']))
        self.assertEqual(self.live(10)['threads'][0]['rolling_tps'], 2)
        row, = self.live(70)['threads']
        self.assertEqual(row['average_tps'], .29)
        self.assertIsNone(row['rolling_tps'])
        self.assertIsNone(row['rolling_output_tokens'])

    def test_cancel_mixed_and_tool_response(self):
        rows = [META,user(ts=T),reply(ts=T+5,toolCalls=[{'id':'a'}]),
                dict(user('result',T+15),content=[{'functionResponse':{}}]),
                reply('b',T+20,model='gemini-pro',toolCalls=[{'id':'b'}])]
        self.write(self.chat,*rows)
        row, = self.live(30, model='gemini-pro')['threads']
        self.assertIsNone(row['average_tps'])
        self.assertEqual(row['rolling_tps'],.2)
        self.assertEqual(self.live(30)['threads'][0]['average_tps'],.4)
        for kind in ('error','cancelled','interrupted'):
            self.write(self.chat,*rows,dict(id='end',type=kind,timestamp=T+25))
            self.assertFalse(self.live(30)['threads'])
            self.assertFalse(self.live(30)['recent'])

    def test_filtered_average_includes_verified_checkpoint(self):
        self.write(self.agy, USER, response(1, model="gemini-4-neon-xhigh", tool_calls=["tool"]),
                   response(3, type="CHECKPOINT", model=None))
        db = self.agy.parents[4] / "conversations/session.db"
        db.parent.mkdir()
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE steps(idx,step_type,status,metadata)")
            conn.executemany("INSERT INTO steps VALUES(?,?,3,?)", [
                (0, 14, metadata(0)), (1, 15, metadata(1, 2, model_id=42)),
                (3, 23, metadata(3, 4, model_id=42))])
        row, = self.live(10, model="gemini-4-neon", origin="orca")["threads"]
        self.assertFalse(row["mixed_model"])
        self.assertEqual(row["output_tokens"], 40)
        self.assertEqual(row["average_tps"], round(40 / 9.75, 2))
        self.assertEqual(row["rolling_tps"], row["average_tps"])

    def test_orca_system_resume_after_final_reply_and_before_first_usage(self):
        system = dict(USER, type="SYSTEM_MESSAGE", step_index=2, created_at=T+3)
        rows = [USER, response(1), system]
        self.write(self.agy, *rows)
        db = self.agy.parents[4] / "conversations/session.db"
        db.parent.mkdir()
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE steps(idx,step_type,status,metadata)")
            conn.executemany("INSERT INTO steps VALUES(?,?,?,?)", [
                (0, 14, 3, metadata(0)), (1, 15, 3, metadata(1, 2))])
            conn.commit()
            self.assertFalse(self.live(4)['threads'])  # Notice alone isn't an active turn.
            conn.execute("INSERT INTO steps VALUES(3,15,8,?)", (metadata(4),))
            conn.commit()
            self.index.last_scan = 0
            waiting, = self.live(5)['threads']
            self.assertTrue(waiting['observed_start'])
            self.assertIsNone(waiting['average_tps'])
            self.assertEqual(self.live(5, model='gemini-4-neon')['pending_model_count'], 1)
            conn.execute("UPDATE steps SET status=3,metadata=? WHERE idx=3", (metadata(4, 6),))
            conn.executemany("INSERT INTO steps VALUES(?,15,3,?)", [
                (5, metadata(8, 10)), (6, metadata(11, 13))])
            conn.commit()
        rows.extend([response(3, created_at=T+4, response_id='r4', model='gemini-4-neon-high', tool_calls=['a']),
                     dict(system, step_index=4, created_at=T+7),
                     response(5, created_at=T+8, response_id='r8', model='gemini-4-neon-high', tool_calls=['b'])])
        self.write(self.agy, *rows)
        filters = dict(provider='antigravity', origin='orca', model='gemini-4-neon')
        active, = self.live(11, **filters)['threads']
        self.assertEqual(active['output_tokens'], 40)
        self.assertEqual(active['average_tps'], round(40 / 6.75, 2))
        self.assertEqual(active['rolling_tps'], active['average_tps'])
        self.write(self.agy, *rows, response(6, created_at=T+11, response_id='r11', model='gemini-4-neon-high'))
        ended = self.live(14, **filters)
        self.assertFalse(ended['threads'])
        segment, = ended['recent']
        self.assertEqual(segment['output_tokens'], 60)
        self.assertTrue(segment['observed_start'])
        self.assertFalse(self.live(73, **filters)['recent'])
        summary = self.index.snapshot(days='all', now=datetime.fromtimestamp(T+15, timezone.utc))['summary']
        self.assertEqual((summary['output_tokens'], summary['speed_samples']), (80, 1))

    def test_mirrors_prefer_verified_steps_and_never_reopen_a_closed_turn(self):
        native = self.index.gemini_home/'antigravity/brain/session/.system_generated/logs/transcript_full.jsonl'
        rows = [USER, response(1, tool_calls=['tool'], response_id=None)]
        for verified, stale in ((self.agy, native), (native, self.agy)):
            with self.subTest(verified=verified):
                self.write(stale, *rows)
                self.write(verified, *rows)
                db = verified.parents[4]/'conversations/session.db'
                db.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(db)) as conn:
                    conn.execute('CREATE TABLE steps(idx,step_type,status,metadata)')
                    conn.executemany('INSERT INTO steps VALUES(?,?,3,?)', [
                        (0, 14, metadata(0)), (1, 15, metadata(1, 2)), (3, 15, metadata(3, 7))])
                    conn.commit()
                active, = self.live(5, origin='orca')['threads']
                self.assertEqual((active['output_tokens'], active['reasoning_output_tokens']), (20, 3))
                self.write(verified, *rows, response(3))
                ended = self.live(10, origin='orca')
                self.assertFalse(ended['threads'])
                recent, = ended['recent']
                self.assertEqual(recent['output_tokens'], 40)
                data = self.index.snapshot(now=datetime.fromtimestamp(T+10, timezone.utc))
                s = data['summary']
                self.assertEqual((s['total_tokens'], s['reasoning_output_tokens'], s['speed_samples']), (360, 6, 1))
                self.assertFalse(data['source']['warnings'])
                db.unlink()

    def test_partial_transcript_tail_does_not_hide_ongoing_activity(self):
        self.write(self.agy, USER, response(1, tool_calls=['tool']))
        with self.agy.open('ab') as stream:
            stream.write(b'{"step_index":')
        active, = self.live(5)['threads']
        self.assertEqual(active['output_tokens'], 20)
        self.write(self.agy, USER, response(1, tool_calls=['tool']), response(2))
        self.assertFalse(self.live(6)['threads'])

    def test_orca_title_refreshes_without_rewriting_transcript(self):
        self.write(self.agy, USER, response(1, tool_calls=['tool']))
        db = self.index.orca_home / 'agent-session-domain.db'
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE agent_session_records(record_json TEXT)")
            for name, provider_sid, expected in [
                ('My task', 'session', 'My task'), ('Renamed', 'session', 'Renamed'),
                (' ', 'session', 'Generated'), (None, 'other', '对话 session')]:
                record = dict(provider='antigravity', conversationName=name,
                              providerHandleChain=[dict(handle=dict(nativeId='session'))],
                              providerConversationTitle=dict(providerSessionId=provider_sid, title='Generated'),
                              body='PRIVATE_SENTINEL')
                conn.execute("DELETE FROM agent_session_records")
                conn.execute("INSERT INTO agent_session_records VALUES (?)", (json.dumps(record),))
                conn.commit()
                self.index.last_scan = 0
                thread, = self.live(10, origin='orca')['threads']
                self.assertEqual((thread['title'], thread['root_title']), (expected, expected))
                data = self.index.snapshot(days='all', now=datetime.fromtimestamp(T+10, timezone.utc))
                self.assertEqual(data['sessions'][0]['title'], expected)
                self.assertEqual(data['threads'][0]['title'], expected)
                self.assertIn(expected, export_csv(data).decode('utf-8-sig'))
                self.assertNotIn('PRIVATE_SENTINEL', json.dumps(data))

    def test_orca_antigravity_activity_and_terminal(self):
        rows = [USER,response(1,tool_calls=['tool']),
                dict(type='GENERIC',created_at=T+8,step_index=2,status='DONE'),
                response(3,created_at=T+9,status='RUNNING')]
        self.write(self.agy,*rows)
        row, = self.live(10,origin='orca',provider='antigravity')['threads']
        self.assertEqual((row['activity_age_seconds'],row['output_tokens'],row['average_tps']), (1,20,2))
        self.assertFalse(self.live(10,origin='other')['threads'])
        for final in (response(3),response(3,status='ERROR'),response(3,status='CANCELED'),
                      dict(type='ERROR_MESSAGE',step_index=3,status='DONE')):
            self.write(self.agy,*rows[:-1],final)
            self.assertFalse(self.live(20)['threads'])
            self.assertFalse(self.live(20)['recent'])
