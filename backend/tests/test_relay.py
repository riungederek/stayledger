import tempfile
import unittest
from pathlib import Path
from stayledger.fixtures import CASE
from stayledger.service import Service
from stayledger.spacetime_relay import relay_once,send_http
from tests.test_backend import TEST_ROOT


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEST_ROOT);self.service=Service(Path(self.temp.name)/'relay.sqlite')
        self.service.command('maya','claims_manager','create_case','SYNC-1',CASE,'seed')
    def tearDown(self):self.temp.cleanup()

    def test_event_and_snapshot_queued_together(self):
        with self.service.connect() as db:
            row=db.execute('SELECT * FROM sync_queue').fetchone()
            self.assertEqual(row['revision'],self.service.get('SYNC-1')['case']['revision'])
            self.assertNotIn('Pacific Loft',row['body'])

    def test_delivery_acknowledges_only_after_success(self):
        seen=[];r=relay_once(self.service,lambda row:seen.append(row),clock=lambda:100)
        self.assertEqual(r['status'],'delivered');self.assertEqual(len(seen),1)
        self.assertEqual(relay_once(self.service,lambda _:None,clock=lambda:100)['status'],'idle')

    def test_network_failure_remains_retryable(self):
        def fail(_):raise ConnectionError('example error')
        self.assertEqual(relay_once(self.service,fail,clock=lambda:100)['status'],'retry')
        self.assertEqual(relay_once(self.service,lambda _:None,clock=lambda:101)['status'],'idle')
        self.assertEqual(relay_once(self.service,lambda _:None,clock=lambda:200)['status'],'delivered')

    def test_expired_worker_lease_is_recovered(self):
        with self.service.connect() as db:db.execute("UPDATE sync_queue SET status='sending',available_at=100,lease='dead-worker'")
        self.assertEqual(relay_once(self.service,lambda _:None,clock=lambda:99)['status'],'idle')
        self.assertEqual(relay_once(self.service,lambda _:None,clock=lambda:101)['status'],'delivered')

    def test_rejected_command_does_not_queue_snapshot(self):
        from stayledger.domain import DomainError
        with self.assertRaises(DomainError):self.service.command('agent','evidence_agent','approve_request','SYNC-1',{},'bad',1)
        with self.service.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM sync_queue').fetchone()[0],1)

    def test_plaintext_remote_endpoint_is_rejected_before_network(self):
        with self.assertRaises(ValueError):send_http({},'http://remote.example','db','test-token')


if __name__=='__main__':unittest.main(verbosity=2)
