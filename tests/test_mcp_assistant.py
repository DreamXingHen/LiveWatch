import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dsh_live_watch.core.events import EventState
from dsh_live_watch.mcp.assistant_tools import AssistantTools
from dsh_live_watch.mcp.server import create_server, TOOL_DEFS
from dsh_live_watch.runtime.storage import Storage
from scripts.agent_worker import Client, process_next


class AssistantMcpTests(unittest.TestCase):
    def test_task_receipt_and_review_use_the_same_event(self):
        with TemporaryDirectory() as root:
            store = Storage(Path(root) / 'test.db')
            events = EventState()
            item = dict(event_id='event-one', captured_at=time.time(), frame_seq=3)
            store.record(item, {'route': 'deep'}, storyboard=b'preview')
            # A restarted MCP server has an empty live event cache.
            store = Storage(Path(root) / 'test.db')
            notices = []

            def review(*, event_id, **options):
                return {'status': 'ok', 'event_id': event_id}, [b'frame']

            server = create_server('127.0.0.1', 0, events, lambda: {}, tool_defs=TOOL_DEFS,
                                   assistant_tools=AssistantTools(store, events, review,
                                                                  on_result=lambda *args: notices.append(args)))
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()

            def call(name, headers=None, **args):
                data = json.dumps(dict(jsonrpc='2.0', id=1, method='tools/call',
                                       params=dict(name=name, arguments=args))).encode()
                req = Request(f'http://127.0.0.1:{server.server_port}/mcp', data=data,
                              headers={'content-type': 'application/json'} | (headers or {}))
                with urlopen(req, timeout=3) as response:
                    content = json.load(response)['result']['content']
                return json.loads(content[0]['text']), content[1:]

            try:
                for headers, code in [({'Origin': 'https://elsewhere.invalid'}, 403),
                                      ({'Host': 'elsewhere.invalid'}, 403),
                                      ({'content-type': 'text/plain'}, 415)]:
                    with self.assertRaises(HTTPError) as reply:
                        call('watch_claim_task', headers=headers, workerId='browser')
                    self.assertEqual(reply.exception.code, code)
                claimed, images = call('watch_claim_task', workerId='test-runner')
                self.assertEqual(claimed['task']['event_id'], item['event_id'])
                self.assertEqual(len(images), 1)
                image, images = call('watch_review', eventId=claimed['task']['event_id'])
                self.assertEqual(image['event_id'], item['event_id'])
                self.assertEqual(len(images), 1)
                finished, _ = call('watch_complete_task', taskId=item['event_id'],
                                   leaseToken=claimed['task']['lease_token'], status='done', summary='确认报错')
                self.assertTrue(finished['ok'])
                retry, _ = call('watch_complete_task', taskId=item['event_id'],
                                leaseToken=claimed['task']['lease_token'], status='done', summary='确认报错')
                self.assertTrue(retry['ok'])
                self.assertEqual(len(notices), 1)
                self.assertEqual(store.event(item['event_id'])['agent_result'], '确认报错')
                empty, _ = call('watch_claim_task', workerId='test-runner')
                self.assertIsNone(empty['task'])

                store.record(dict(item, event_id='event-two'), {'route': 'deep'}, storyboard=b'preview')
                command = [sys.executable, '-c',
                           'import json,sys; d=json.load(sys.stdin); assert d["images"]; '
                           'print(json.dumps({"summary":d["task"]["event_id"]}))']
                self.assertTrue(process_next(Client(server.server_port), 'worker-process', command, 0))
                self.assertEqual(store.event('event-two')['agent_result'], 'event-two')
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)
