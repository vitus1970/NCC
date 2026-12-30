import sys
import unittest
from pathlib import Path
from dataclasses import replace
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from safety import Gate, Drive, Space, Observation, Mode

A='11111111-1111-4111-8111-111111111111'
B='22222222-2222-4222-8222-222222222222'
T=100000.0

class GateTests(unittest.TestCase):
    def setUp(self):
        self.g=Gate(A,B)
        space=Space(2_000_000_000_000,1_000_000_000_000,T)
        self.a=Drive(A,'disk1','mount1',True,True,True,True,True,True,'active',space)
        self.b=Drive(B,'disk2','mount2',True,True,True,True,True,True,'active',space,True)
    def obs(self, a=None, b=None, t=T, ok=True):
        return Observation(a or self.a,b or self.b,t,ok)
    def healthy(self):
        self.assertEqual(self.g.update(self.obs(),T).mode,Mode.RECOVERING)
    def verify(self):
        self.healthy()
        ticket=self.g.begin_backup(T)
        self.assertIsNotNone(ticket)
        self.assertTrue(self.g.finish_backup(ticket,T,copy_ok=True,verification_ok=True).allow_client_writes)
    def test_startup(self):
        self.assertEqual(self.g.decision(T).mode,Mode.OFFLINE)
        self.assertIsNone(self.g.begin_backup(T))
    def test_healthy_not_verified(self):
        self.healthy()
        self.assertFalse(self.g.decision(T).allow_client_writes)
    def test_verified(self):
        self.verify()
    def test_backup_missing(self):
        self.verify()
        d=self.g.update(self.obs(b=replace(self.b,present=False)),T+1)
        self.assertEqual(d.mode,Mode.READ_ONLY)
        self.assertIsNone(self.g.begin_backup(T+1))
    def test_source_missing(self):
        self.verify()
        self.assertEqual(self.g.update(self.obs(a=replace(self.a,present=False)),T+1).mode,Mode.OFFLINE)
    def test_same_disk(self):
        self.verify()
        self.assertEqual(self.g.update(self.obs(b=replace(self.b,physical_key='disk1')),T+1).mode,Mode.OFFLINE)
    def test_wrong_uuid(self):
        self.verify()
        self.assertFalse(self.g.update(self.obs(b=replace(self.b,uuid=A)),T+1).allow_client_writes)
    def test_stale_monitor(self):
        self.verify()
        self.assertEqual(self.g.decision(T+1921).mode,Mode.OFFLINE)
    def test_monitor_error(self):
        self.verify()
        self.assertEqual(self.g.update(self.obs(ok=False),T+1).mode,Mode.OFFLINE)
    def test_backup_space_low(self):
        self.verify()
        d=self.g.update(self.obs(b=replace(self.b,space=Space(2_000_000_000_000,0,T))),T+1)
        self.assertIn('backup_space_low',d.reasons)
        self.assertFalse(d.allow_client_writes)
    def test_source_space_low(self):
        self.verify()
        self.assertFalse(self.g.update(self.obs(a=replace(self.a,space=Space(2_000_000_000_000,0,T))),T+1).allow_client_writes)
    def test_no_smart(self):
        self.verify()
        self.assertEqual(self.g.update(self.obs(b=replace(self.b,smart_ok=None)),T+1).mode,Mode.READ_ONLY)
    def test_smart_failed(self):
        self.verify()
        self.assertFalse(self.g.update(self.obs(b=replace(self.b,smart_ok=False)),T+1).allow_client_writes)
    def test_standby(self):
        self.verify()
        d=self.g.update(self.obs(a=replace(self.a,power_state='standby'),b=replace(self.b,power_state='standby')),T+1)
        self.assertTrue(d.allow_client_writes)
    def test_reconnect_requires_fresh_backup(self):
        self.verify()
        self.g.update(self.obs(b=replace(self.b,present=False)),T+1)
        self.assertEqual(self.g.update(self.obs(t=T+2),T+2).mode,Mode.RECOVERING)
        ticket=self.g.begin_backup(T+2)
        self.assertTrue(self.g.finish_backup(ticket,T+2,copy_ok=True,verification_ok=True).allow_client_writes)
    def test_mount_change_invalidates(self):
        self.verify()
        self.assertFalse(self.g.update(self.obs(b=replace(self.b,mount_key='mount3')),T+1).allow_client_writes)
    def test_inflight_ticket_revoked(self):
        self.healthy()
        ticket=self.g.begin_backup(T)
        self.g.update(self.obs(b=replace(self.b,present=False)),T+1)
        self.g.update(self.obs(t=T+2),T+2)
        self.assertFalse(self.g.finish_backup(ticket,T+2,copy_ok=True,verification_ok=True).allow_client_writes)
    def test_no_parallel_backup(self):
        self.healthy()
        self.assertIsNotNone(self.g.begin_backup(T))
        self.assertIsNone(self.g.begin_backup(T))
    def test_copy_failure(self):
        self.verify()
        ticket=self.g.begin_backup(T+1)
        self.assertFalse(self.g.finish_backup(ticket,T+1,copy_ok=False,verification_ok=False).allow_client_writes)
    def test_verification_failure(self):
        self.verify()
        ticket=self.g.begin_backup(T+1)
        self.assertFalse(self.g.finish_backup(ticket,T+1,copy_ok=True,verification_ok=False).allow_client_writes)
    def test_external_failure(self):
        self.verify()
        self.assertFalse(self.g.report_failure(T+1).allow_client_writes)
    def test_backup_not_writable(self):
        self.verify()
        self.assertFalse(self.g.update(self.obs(b=replace(self.b,backup_writable=False)),T+1).allow_client_writes)
    def test_expired_backup(self):
        self.verify()
        t=T+26*3600+1
        self.a=replace(self.a,space=replace(self.a.space,measured_at=t))
        self.b=replace(self.b,space=replace(self.b.space,measured_at=t))
        self.assertEqual(self.g.update(self.obs(t=t),t).mode,Mode.RECOVERING)
    def test_stale_space(self):
        self.verify()
        t=T+26*3600+1
        self.assertIn('backup_space_unknown',self.g.update(self.obs(t=t),t).reasons)
    def test_out_of_order(self):
        self.verify()
        self.assertEqual(self.g.update(self.obs(t=T-1),T+1).mode,Mode.OFFLINE)
    def test_impossible_free_space(self):
        self.verify()
        self.assertFalse(self.g.update(self.obs(b=replace(self.b,space=Space(100,101,T))),T+1).allow_client_writes)

if __name__=='__main__':
    unittest.main()
