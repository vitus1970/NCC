"""Simulated smartctl 7.3/7.4 text+JSON and 7.5 power field, scheduler and safety."""
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from smart import parse, argv, timer_code, Reading, Runner, CommandTimeout, failure_diagnostic
from smart_worker import Worker
from smart_state import checked_smart
from inventory import match_pair
from status import Config, Monitor, demo_view
from mount_core import Binding, MountError
from mount_worker import MountWorker
from dashboard import render, status_text
from test_mount_worker import P,Q,CFG, inv, FakeBackend
from time import monotonic
from tempfile import TemporaryDirectory
from standby_test import Claims

CFG=replace(CFG,source_power_interval_minutes=120,backup_power_interval_minutes=120,backup_standby_hold_hours=2)

VALUES={"temperature_c":29,"power_on_hours":12345,"reallocated":0,"pending":0,"uncorrectable":0}

def reply(rc=0,lines=None,**data):
    return {"smartctl":{"exit_status":rc,"output":lines or ["Power mode is:    ACTIVE or IDLE"]},**data}

def full(rc=0,passed=True,counters=(0,0,0),**kwargs):
    return reply(rc,smart_status={"passed":passed},temperature={"current":29},
                 power_on_time={"hours":12345},ata_smart_attributes={"table":[
                     {"id":i,"raw":{"value":v}} for i,v in zip((5,197,198),counters)
                 ]},**kwargs)

class ParseTests(unittest.TestCase):
    def test_legacy_full_information(self):
        r=parse(full(),0,"full")
        self.assertEqual((r.power,r.level,r.values),("active_idle","ok",VALUES))
    def test_modern_power_json(self):
        r=parse(reply(0,["header"],power_mode={"name":"ACTIVE or IDLE"}),0,"power")
        self.assertEqual(r.power,"active_idle")
    def test_power_only(self):
        r=parse(reply(0,["Device is in ACTIVE or IDLE mode"]),0,"power")
        self.assertEqual(r.power,"active_idle")
        self.assertIsNone(r.values)
    def test_standby(self):
        r=parse(reply(196,["Device is in STANDBY mode, exit(196)"]),196,"full")
        self.assertEqual(r.power,"standby");self.assertIsNone(r.values)
    def test_sleep_not_assumed_standby(self):
        self.assertEqual(parse(reply(196,["Device is in SLEEP mode, exit(196)"]),196,"full").power,"unknown")
    def test_guard_unsupported(self):
        r=parse(reply(197,["CHECK POWER MODE not implemented, exit(197)"]),197,"full")
        self.assertEqual(r.power,"unsupported")
        self.assertIsNone(r.values)
    def test_error_no_false_success(self):
        self.assertEqual(parse(full(4),4,"full").level,"unknown")
        self.assertEqual(parse(full(8,False),8,"full").level,"critical")
        self.assertEqual(parse(full(12,False),12,"full").level,"critical")
    def test_pending_sector(self):
        self.assertEqual(parse(full(counters=(0,3,0)),0,"full").level,"critical")
    def test_uncorrectable(self):
        self.assertEqual(parse(full(counters=(0,0,1)),0,"full").level,"critical")
    def test_reallocated(self):
        self.assertEqual(parse(full(counters=(1,0,0)),0,"full").level,"warning")
    def test_missing_counter_never_zero(self):
        d=full();d["ata_smart_attributes"]["table"].pop()
        r=parse(d,0,"full")
        self.assertEqual(r.level,"unknown");self.assertIsNone(r.values["uncorrectable"])
    def test_malformed_counter(self):
        self.assertEqual(parse(full(counters=(True,0,0)),0,"full").level,"unknown")
    def test_missing_smart_pass(self):
        d=full();del d["smart_status"]
        self.assertEqual(parse(d,0,"full").level,"unknown")
    def test_history(self):
        self.assertEqual(parse(full(32),32,"full").level,"warning")
    def test_unconfirmed_power(self):
        d=full();d["smartctl"]["output"]=["unrecognized"]
        self.assertEqual(parse(d,0,"full").level,"unknown")
    def test_no_check_on_corrupt_exit(self):
        self.assertEqual(parse(full(),4,"full").level,"unknown")
    def test_malformed_json(self):
        for val in (None,[],{},{"smartctl":True}):
            self.assertEqual(parse(val,0,"full").power,"unknown")
    def test_invalid_short_json_argument_reported(self):
        # The exact error category that was hidden by 0.3.0's text-only regex.
        d=reply(1,["Usage"])
        d["smartctl"]["messages"]=[{"severity":"error","string":"=======> INVALID ARGUMENT TO --json: =o"}]
        r=parse(d,1,"full")
        self.assertIn("INVALID ARGUMENT",r.detail)
        self.assertEqual((r.power,r.level),("unknown","unknown"))
    def test_message_without_error_keyword_reported(self):
        d=reply(1,["Usage"])
        d["smartctl"]["messages"]=[{"severity":"error","string":"A problem specific to this tool"}]
        self.assertIn("A problem specific to this tool",parse(d,1,"full").detail)
    def test_diagnostic_non_json(self):
        self.assertIn("INVALID ARGUMENT",failure_diagnostic(b"=======> INVALID ARGUMENT TO --json: =o\n"))
    def test_diagnostic_bounded_and_sanitized(self):
        d=reply(1,["Usage"])
        d["smartctl"]["messages"]=[{"severity":"error","string":"a\x1b"+"x"*2000} for _ in range(10)]
        r=parse(d,1,"full")
        self.assertNotIn("\x1b",r.detail)
        self.assertLess(len(r.detail),1000)
    def test_timer_confirmation(self):
        self.assertTrue(parse(reply(0,["Power mode is:    ACTIVE or IDLE","Standby timer set to 241 (30 minutes)"]),0,"timer").timer_ok)
        self.assertFalse(parse(reply(),0,"timer").timer_ok)
        self.assertFalse(parse(reply(4),4,"timer").timer_ok)

class CommandTests(unittest.TestCase):
    def test_timer_mapping(self):
        for minutes,code in ((1,12),(20,240),(30,241),(60,242),(330,251)):
            self.assertEqual(timer_code(minutes),code)
        for minutes in (0,21,31,331,True,"30",None):
            with self.assertRaises(ValueError):timer_code(minutes)
    def test_fixed_safe_arguments(self):
        for op in ("power","full","timer"):
            args=argv(op,7,30)
            self.assertEqual(args[-1],"/proc/self/fd/7")
            self.assertIn("standby,196,197",args)
            self.assertIn("--json=o",args)
            self.assertNotIn("-j=o",args)
            self.assertIn("sat",args)
            self.assertNotIn("-t",args)
            self.assertNotIn("standby,now",args)
            self.assertEqual("-s" in args,op=="timer")
        with self.assertRaises(ValueError):argv("shell",7,30)
    def test_config_defaults(self):
        c=Config.from_dict({})
        self.assertTrue(c.smart_enabled)
        self.assertFalse(c.standby_timer_enabled)
        self.assertEqual((c.smart_interval_hours,c.source_power_interval_minutes,c.backup_power_interval_minutes,c.standby_minutes,c.passive_io_interval_minutes,c.backup_standby_hold_hours),(24,1440,1440,30,5,12))
    def test_bad_options(self):
        for d in ({"smart_enabled":"true"},{"smart_interval_hours":0},
                  {"source_power_interval_minutes":5},{"backup_power_interval_minutes":1441},{"passive_io_interval_minutes":4},{"backup_standby_hold_hours":25},{"standby_minutes":31},{"standby_timer_enabled":1}):
            self.assertTrue(Config.from_dict(d).error)
    def test_version_gate(self):
        with patch("smart.subprocess.run",return_value=Mock(stdout=b"smartctl 7.2 old")):
            with self.assertRaises(RuntimeError):Runner().version()
        with patch("smart.subprocess.run",return_value=Mock(stdout=b"smartctl 7.4 new")):
            self.assertEqual(Runner().version(),"smartctl 7.4")

    def test_preflight_has_no_device_argument(self):
        with patch("smart.subprocess.run",return_value=Mock(returncode=0,stdout=b"help")) as run:
            Runner().preflight(30,True)
            self.assertEqual(run.call_count,3)
            for x in run.call_args_list:
                cmd=x.args[0]
                self.assertIn("--json=o",cmd)
                self.assertEqual(cmd[-1],"--help")
                self.assertFalse(any("/dev/" in a or "/proc/self/fd/" in a for a in cmd))
                self.assertFalse(x.kwargs.get("shell",False))
    def test_preflight_without_timer(self):
        with patch("smart.subprocess.run",return_value=Mock(returncode=0,stdout=b"help")) as run:
            Runner().preflight(30,False)
            self.assertEqual(run.call_count,2)
            self.assertTrue(all("-s" not in x.args[0] for x in run.call_args_list))
    def test_preflight_aborts_on_nonzero_exit(self):
        with patch("smart.subprocess.run",return_value=Mock(returncode=1,stdout=b"INVALID ARGUMENT")) as run:
            with self.assertRaisesRegex(RuntimeError,"INVALID ARGUMENT"):
                Runner().preflight(30,True)
            self.assertEqual(run.call_count,1)

class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.now=int(monotonic())  # exact synthetic whole-second clock for interval assertions
        self.inventory=inv(P,Q)
        self.mount_records=[]
        self.records=[]
        self.cfg=CFG
        self.mount=MountWorker(self.cfg,FakeBackend(),lambda:self.inventory,self.mount_records.append,lambda:self.now)
        assert self.mount.start()
        self.runner=Mock()
        self.io_reader=Mock(return_value=(0,)*17)
        self.scsi_reader=Mock(return_value=(0,)*3)
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.claims=Claims(Path(self.temp.name))
        self.runner.run.return_value=Reading("active_idle","ok",VALUES,detail="admin secret")
        self.patch=patch("smart_worker.LinuxBackend.selected_path",return_value=Path("/dev/sda"))
        self.patch.start()
        self.addCleanup(self.patch.stop)
    def make(self,cfg=None):
        w=Worker(cfg or self.cfg,self.runner,lambda:self.inventory,lambda:self.mount_records[-1],
                 lambda d:self.records.append(json.loads(json.dumps(d))),lambda:self.now,io_reader=self.io_reader,claims=self.claims,scsi_reader=self.scsi_reader)
        w.start()
        return w
    def advance(self,seconds):
        self.now+=seconds
        assert self.mount.tick()
    def advancing_clock(self):
        # Unlike a fixed clock, every read is a slightly later timestamp.
        # Regression: 0.3.4 postponed both initial reads indefinitely.
        self.now+=0.0001
        return self.now

    def test_first_smart_due_with_advancing_monotonic_clock(self):
        cfg=replace(CFG,standby_timer_enabled=True)
        def command(op,*_):
            if op=="timer":return Reading("active_idle",timer_ok=True)
            return Reading("active_idle","ok",VALUES)
        self.runner.run.side_effect=command
        w=self.make(cfg)
        w.clock=self.advancing_clock
        w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list],
                         ["full","timer","full","timer"])
        self.assertEqual(w.roles["backup"]["timer_state"],"applied")
        self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_count,4)

    def test_initial_sleep_retry_only_at_regular_slot_advancing_clock(self):
        cfg=replace(CFG,source_power_interval_minutes=1440,
                    backup_power_interval_minutes=1440,standby_timer_enabled=True)
        w=self.make(cfg)
        self.runner.run.return_value=Reading("standby")
        w.clock=self.advancing_clock
        w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list],["full","full"])
        self.assertEqual(w.roles["backup"]["timer_state"],"pending")
        for _ in range(287):
            self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.advance(301);w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list],["full"]*4)

    def test_outside_requests_warning_excludes_own_commands(self):
        counts={P.uuid:0,Q.uuid:0}
        self.scsi_reader.side_effect=lambda b:(counts[b.uuid],counts[b.uuid],0)
        def command(op,b,*_):
            counts[b.uuid]+=5
            return Reading("active_idle","ok",VALUES)
        self.runner.run.side_effect=command
        w=self.make();w.tick()
        self.assertEqual(w.roles["source"]["scsi_io"]["outside_ata"]["state"],"baseline")
        for _ in range(2):
            counts[P.uuid]+=5
            self.advance(600);w.tick()
        self.assertEqual(w.roles["source"]["scsi_io"]["outside_ata"]["state"],"repeated")
        self.assertEqual(w.roles["backup"]["scsi_io"]["outside_ata"]["state"],"quiet")
        self.assertEqual(self.runner.run.call_count,2)
        m=Monitor(self.cfg,lambda:self.inventory,lambda:self.mount_records[-1],lambda:self.records[-1])
        with patch("status.monotonic",return_value=self.now):
            m.refresh(force=True)
            admin=m.view(True)
            public=m.view()
        self.assertIn("mögliche Fremdzugriffe",render(admin,True).decode())
        self.assertNotIn("mögliche Fremdzugriffe",render(public,False).decode())
        self.assertNotIn("outside_ata",json.dumps(public))

    def test_udev_diagnosis_is_admin_only(self):
        self.inventory=inv(replace(P,udev_ata="enabled"),replace(Q,udev_ata="disabled",udev_smart_access="none"))
        m=Monitor(self.cfg,lambda:self.inventory,lambda:self.mount_records[-1])
        m.refresh(force=True)
        admin=m.view(True)
        public=m.view()
        self.assertEqual(admin["roles"][1]["partition"]["udev_ata"],"disabled")
        self.assertIn("0 – ATA-Merkmal ausgeblendet",render(admin,True).decode())
        self.assertNotIn("udev ID_ATA",render(public,False).decode())
        self.assertNotIn("udev_ata",json.dumps(public))

    def test_demo_new_diagnosis_is_fictitious_and_admin_only(self):
        admin=demo_view("mount",True)
        public=demo_view("mount",False)
        self.assertTrue(admin["demo"])
        self.assertIn("mögliche Fremdzugriffe",render(admin,True).decode())
        self.assertIn("0 – ATA-Merkmal ausgeblendet",render(admin,True).decode())
        self.assertNotIn("udev ID_ATA",render(public,False).decode())
        self.assertNotIn("outside_ata",json.dumps(public))

    def test_new_defaults_ignore_obsolete_shared_interval(self):
        cfg=Config.from_dict({"power_interval_minutes":120})
        self.assertFalse(cfg.error)
        self.assertEqual((cfg.source_power_interval_minutes,cfg.backup_power_interval_minutes,
                          cfg.passive_io_interval_minutes,cfg.backup_standby_hold_hours),(1440,1440,5,12))

    def test_independent_power_and_smart_intervals(self):
        cfg=replace(CFG,source_power_interval_minutes=60,backup_power_interval_minutes=1440,
                    smart_interval_hours=2)
        w=self.make(cfg);w.tick()
        self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.advance(3300);w.tick()
        self.assertEqual([(c.args[0],c.args[1].uuid) for c in self.runner.run.call_args_list[2:]],
                         [("power",P.uuid)])
        self.advance(3600);w.tick()
        self.assertEqual([(c.args[0],c.args[1].uuid) for c in self.runner.run.call_args_list[-2:]],
                         [("full",P.uuid),("full",Q.uuid)])

    def test_24h_defaults_no_ata_during_passive_measurements(self):
        cfg=replace(CFG,source_power_interval_minutes=1440,backup_power_interval_minutes=1440)
        w=self.make(cfg);w.tick()
        for _ in range(287):
            self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.assertEqual(w.roles["backup"]["block_io"]["quiet_seconds"],86100)
        self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_count,4)

    def test_12h_hold_and_post_test_before_24h_regular_slot(self):
        cfg=replace(CFG,backup_standby_test_id=2,source_power_interval_minutes=1440,
                    backup_power_interval_minutes=1440,backup_standby_hold_hours=12)
        w=self._test_worker(cfg=cfg)
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"waiting_io")
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["hold_minutes"],720)
        self.assertEqual(w.roles["backup"]["next_ata_kind"],"post_test")
        self.assertEqual(w.roles["backup"]["next_ata_at"],w.roles["backup"]["standby_test"]["hold_until"])
        for _ in range(143):
            self.advance(300);w.tick()
        self.assertEqual(len(self.runner.run.call_args_list),3)
        self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_args_list[-1].args[0],"power")
        self.assertEqual(self.runner.run.call_args_list[-1].args[1].uuid,Q.uuid)
        self.assertEqual(w.roles["backup"]["standby_test"]["post_power"],"active_idle")
        self.assertEqual(w.roles["backup"]["next_ata_kind"],"regular")
        self.advance(300);w.tick()
        self.assertEqual(len(self.runner.run.call_args_list),4)

    def test_hold_overrides_due_full_smart(self):
        cfg=replace(CFG,backup_standby_test_id=2,backup_standby_hold_hours=12,
                    backup_power_interval_minutes=30,smart_interval_hours=1)
        w=self._test_worker(cfg=cfg)
        self.advance(1800);w.tick()
        for _ in range(143):
            self.advance(300);w.tick()
        ops=[c.args[0] for c in self.runner.run.call_args_list if c.args[1].uuid==Q.uuid]
        self.assertEqual(ops,["full","standby_now"])
        self.advance(300);w.tick()
        self.advance(300);w.tick()
        ops=[c.args[0] for c in self.runner.run.call_args_list if c.args[1].uuid==Q.uuid]
        self.assertEqual(ops,["full","standby_now","power"])

    def test_scsi_history_is_passive_and_admin_only(self):
        w=self.make();w.tick()
        self.scsi_reader.return_value=(4,4,0)
        self.advance(300);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        row=w.roles["backup"]
        self.assertEqual(row["scsi_io"]["requests"],4)
        self.assertEqual(len(row["command_history"]),1)
        self.assertEqual(row["command_history"][0]["scsi_delta"],{"requests":0,"completed":0,"errors":0})
        m=Monitor(self.cfg,lambda:self.inventory,lambda:self.mount_records[-1],lambda:self.records[-1])
        with patch("status.monotonic",return_value=self.now):
            m.refresh(force=True)
            admin=m.view(True)
            public=m.view()
        for key in ("scsi_io","command_history","next_ata_at","next_capacity_at"):
            self.assertIn(key,admin["roles"][1])
            self.assertNotIn(key,public["roles"][1])
        html=render(admin,True).decode()
        self.assertIn("Passive SCSI-Diagnose",html)
        self.assertIn("Nächste geplante ATA-/SMART-Abfrage",html)
        self.assertNotIn("Passive SCSI-Diagnose",render(public,False).decode())

    def test_scsi_unavailable_does_not_trigger_command(self):
        self.scsi_reader.side_effect=OSError("unsupported")
        w=self.make();w.tick()
        self.advance(300);w.tick()
        self.assertEqual(w.roles["backup"]["scsi_io"]["state"],"unknown")
        self.assertIsNone(w.roles["backup"]["command_history"][0]["scsi_delta"])
        self.assertEqual(self.runner.run.call_count,2)

    def test_freshness_uses_passive_interval(self):
        w=self.make();w.tick()
        state,roles=checked_smart(self.records[-1],CFG,match_pair(P.uuid,Q.uuid,self.inventory),
                                 "mounted",self.now+481,admin=True)
        self.assertEqual((state,roles),("unknown",{}))

    def test_interval(self):
        w=self.make()
        w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list],["full","full"])
        self.advance(1800);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.advance(5400);w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list[-2:]],["power","power"])
        self.advance(79200);w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list[-2:]],["full","full"])
    def test_standby_skip_and_cache(self):
        w=self.make();w.tick()
        last=w.roles["source"]["smart_at"]
        self.runner.run.return_value=Reading("standby")
        self.advance(86400);w.tick()
        self.assertEqual(w.roles["source"]["values"],VALUES)
        self.assertEqual(w.roles["source"]["smart_at"],last)
        self.assertEqual(w.roles["source"]["power"],"standby")
        self.advance(1800);w.tick()
        self.assertEqual(self.runner.run.call_count,4)
        self.advance(5400);w.tick()
        self.assertEqual(self.runner.run.call_args.args[0],"full")
    def test_unsupported_no_more_commands(self):
        w=self.make(replace(CFG,standby_timer_enabled=True))
        self.runner.run.return_value=Reading("unsupported")
        w.tick();self.advance(7200);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.assertTrue(w.roles["source"]["blocked"])
        self.assertIn("beide Laufwerke",self.records[-1]["message"])
        m=Monitor(CFG,lambda:self.inventory,lambda:self.mount_records[-1],lambda:self.records[-1])
        with patch("status.monotonic",return_value=self.now):
            m.refresh(force=True)
            self.assertIn("Ausgesetzt (beide HDDs)",render(m.view(True),True).decode())
    def test_timer_once_guarded(self):
        def command(op,*_):
            if op=="timer":return Reading("active_idle",timer_ok=True)
            return Reading("active_idle","ok",VALUES)
        self.runner.run.side_effect=command
        w=self.make(replace(CFG,standby_timer_enabled=True));w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list],["full","timer","full","timer"])
        self.advance(7200);w.tick()
        self.assertEqual([x.args[0] for x in self.runner.run.call_args_list[-2:]],["power","power"])
        self.assertEqual(w.roles["source"]["timer_state"],"applied")
    def test_passive_between_power_queries(self):
        def command(op,*_):
            if op=="timer":return Reading("active_idle",timer_ok=True)
            return Reading("active_idle","ok",VALUES)
        self.runner.run.side_effect=command
        w=self.make(replace(CFG,standby_timer_enabled=True));w.tick()
        self.assertEqual(self.runner.run.call_count,4)
        self.assertEqual(w.roles["backup"]["block_io"]["scope"],"timer")
        self.advance(1800);w.tick()
        self.assertEqual(self.runner.run.call_count,4)
        self.assertEqual(w.roles["backup"]["block_io"]["quiet_seconds"],1800)
        self.assertEqual(w.roles["backup"]["standby_observation"],"waiting")
        self.advance(5400);w.tick()
        self.assertEqual(self.runner.run.call_count,6)
        self.assertEqual(w.roles["backup"]["standby_observation"],"active_after_target")
        self.runner.run.side_effect=lambda *_:Reading("standby")
        self.advance(7200);w.tick()
        self.assertEqual(w.roles["backup"]["standby_observation"],"standby_reported")

    def test_passive_failure_does_not_add_ata_queries(self):
        self.io_reader.side_effect=OSError("test")
        w=self.make();w.tick()
        self.assertEqual(w.roles["backup"]["block_io"]["state"],"unknown")
        self.advance(1800);w.tick()
        self.assertEqual(self.runner.run.call_count,2)

    def test_passive_while_ata_blocked(self):
        self.runner.run.return_value=Reading("unsupported")
        w=self.make();w.tick()
        self.advance(1800);w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.assertEqual(w.roles["backup"]["block_io"]["state"],"observed")

    def test_io_admin_only_and_cached(self):
        w=self.make();w.tick()
        self.advance(1800);w.tick()
        m=Monitor(CFG,lambda:self.inventory,lambda:self.mount_records[-1],lambda:self.records[-1])
        with patch("status.monotonic",return_value=self.now):
            m.refresh(force=True)
            public=m.view()
            admin=m.view(True)
            self.assertNotIn("block_io",public["roles"][0])
            self.assertIn("standby_observation",public["roles"][0])
            self.assertEqual(admin["roles"][0]["block_io"]["reads"],0)
            self.assertIn("Passive Block-I/O-Diagnose",render(admin,True).decode())
            self.assertNotIn("Passive Block-I/O-Diagnose",render(public,False).decode())
            self.assertFalse(admin["reads"]);self.assertFalse(admin["writes"])
        self.assertEqual(self.runner.run.call_count,2)

    def test_stale_io_cache(self):
        w=self.make();w.tick()
        r=self.records[-1]
        r["roles"]["backup"]["block_io"]["sample_mono"]=self.now-7200
        state,roles=checked_smart(r,CFG,match_pair(P.uuid,Q.uuid,self.inventory),"mounted",self.now,admin=True)
        self.assertEqual((state,roles["backup"]["block_io"]["state"]),("monitoring","unknown"))

    def _test_worker(self, *, reading=None, cfg=None):
        def command(op,binding,*_):
            if op=="standby_now":
                return reading or Reading("unknown",standby_ok=True,detail="ACK")
            if op=="power":
                return Reading("active_idle")
            if op=="timer":
                return Reading("active_idle",timer_ok=True)
            return Reading("active_idle","critical" if binding.uuid==P.uuid else "ok",VALUES)
        self.runner.run.side_effect=command
        w=self.make(cfg or replace(CFG,backup_standby_test_id=1))
        w.tick()
        return w

    def _test_calls(self):
        return [x for x in self.runner.run.call_args_list if x.args[0]=="standby_now"]

    def test_opt_in_only_backup_healthy_and_quiet(self):
        w=self._test_worker()
        self.assertFalse(self._test_calls())
        self.advance(1799);w.tick()
        self.assertFalse(self._test_calls())
        self.advance(1);w.tick()
        calls=self._test_calls()
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0].args[1].uuid,Q.uuid)
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"accepted")
        self.assertEqual(w.roles["backup"]["power"],"unknown")
        self.assertIsNone(w.roles["backup"]["power_at"])
        self.assertTrue(self.claims.consumed(1))
        # source remains independently monitored; backup gets no ATA for 2 h.
        self.advance(5400);w.tick()
        self.assertEqual(len(self._test_calls()),1)
        self.assertFalse(any(c.args[0]=="power" and c.args[1].uuid==Q.uuid
                             for c in self.runner.run.call_args_list))
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["post_power"],"active_idle")
        self.assertEqual(len(self._test_calls()),1)

    def test_hold_even_with_short_power_interval(self):
        cfg=replace(CFG,backup_standby_test_id=1,backup_power_interval_minutes=30)
        w=self._test_worker(cfg=cfg)
        self.advance(1800);w.tick()
        self.assertEqual(len(self._test_calls()),1)
        for _ in range(3):
            self.advance(1800);w.tick()
        self.assertFalse(any(c.args[0]=="power" and c.args[1].uuid==Q.uuid
                             for c in self.runner.run.call_args_list))
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["post_power"],"active_idle")

    def test_timeout_consumes_id(self):
        w=self._test_worker()
        orig=self.runner.run.side_effect
        def command(op,*args):
            if op=="standby_now":
                raise CommandTimeout("test")
            return orig(op,*args)
        self.runner.run.side_effect=command
        self.advance(1800)
        with self.assertRaises(CommandTimeout):
            w.tick()
        self.assertTrue(self.claims.consumed(1))
        w=self._test_worker()
        self.advance(1800);w.tick()
        self.assertEqual(len(self._test_calls()),1)
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"consumed")

    def test_no_test_stale_smart(self):
        w=self._test_worker()
        w.roles["backup"]["smart_mono"]=self.now-7201
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"waiting_health")
        self.assertFalse(self._test_calls())

    def test_no_test_after_restart_same_id(self):
        w=self._test_worker()
        self.advance(1800);w.tick()
        count=len(self._test_calls())
        w=self._test_worker()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"consumed")
        self.advance(1800);w.tick()
        self.assertEqual(len(self._test_calls()),count)

    def test_no_test_with_default_id(self):
        w=self._test_worker(cfg=CFG)
        self.advance(7200);w.tick()
        self.assertFalse(self._test_calls())
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"disabled")

    def test_no_test_bad_health_or_unknown_io(self):
        w=self._test_worker()
        w.roles["backup"]["level"]="critical"
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"waiting_health")
        w.roles["backup"]["level"]="ok"
        self.io_reader.side_effect=OSError("test")
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"waiting_io")
        self.assertFalse(self._test_calls())
        self.assertFalse(self.claims.consumed(1))

    def test_no_test_if_io_activity(self):
        w=self._test_worker()
        self.io_reader.return_value=(1,)+(0,)*16
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"waiting_io")
        self.assertFalse(self._test_calls())

    def test_claim_failure_no_command(self):
        w=self._test_worker()
        with patch.object(self.claims,"claim",side_effect=OSError("test")):
            self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"claim_error")
        self.assertFalse(self._test_calls())

    def test_io_change_after_claim_consumes_without_command(self):
        w=self._test_worker()
        z=(0,)*17
        self.io_reader.side_effect=[z,z,(1,)+(0,)*16]
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"aborted_activity")
        self.assertTrue(self.claims.consumed(1))
        self.assertFalse(self._test_calls())

    def test_unconfirmed_blocks_backup(self):
        w=self._test_worker(reading=Reading("unknown",detail="failure"))
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"unconfirmed")
        self.assertIn("backup",w.blocked)
        self.advance(7200);w.tick()
        self.assertEqual(len(self._test_calls()),1)
        self.assertFalse(any(c.args[0]=="power" and c.args[1].uuid==Q.uuid
                             for c in self.runner.run.call_args_list))

    def test_guard_skip_reports_standby(self):
        w=self._test_worker(reading=Reading("standby"))
        self.advance(1800);w.tick()
        self.assertEqual(w.roles["backup"]["standby_test"]["state"],"already_standby")
        self.assertEqual(w.roles["backup"]["power"],"standby")

    def test_never_direct_on_source_or_without_claim(self):
        w=self._test_worker()
        for role in ("source","backup"):
            with self.assertRaises(MountError):
                w.command(role,"standby_now")
        self.assertFalse(self._test_calls())

    def test_admin_only_test_details(self):
        cfg=replace(CFG,backup_standby_test_id=1)
        w=self._test_worker(cfg=cfg)
        self.advance(1800);w.tick()
        m=Monitor(cfg,lambda:self.inventory,lambda:self.mount_records[-1],lambda:self.records[-1])
        with patch("status.monotonic",return_value=self.now):
            m.refresh(force=True)
            admin=m.view(True)
            public=m.view()
        self.assertEqual(admin["roles"][1]["standby_test"]["state"],"accepted")
        self.assertNotIn("standby_test",public["roles"][1])
        self.assertIn("Einmaliger Backup-Standby-Test",render(admin,True).decode())
        self.assertNotIn("Einmaliger Backup-Standby-Test",render(public,False).decode())
        self.assertFalse(admin["writes"]);self.assertFalse(admin["reads"])

    def test_timer_never_on_sleeping_disk(self):
        self.runner.run.return_value=Reading("standby")
        w=self.make(replace(CFG,standby_timer_enabled=True));w.tick()
        self.assertEqual(self.runner.run.call_count,2)
        self.assertEqual(w.roles["source"]["timer_state"],"pending")
    def test_timer_never_on_bad_smart(self):
        self.runner.run.return_value=Reading("active_idle","critical",VALUES)
        w=self.make(replace(CFG,standby_timer_enabled=True));w.tick()
        self.assertEqual(self.runner.run.call_count,2)
    def test_disconnect_before_query(self):
        w=self.make();self.inventory=inv(P)
        with self.assertRaises(MountError):w.tick()
        self.runner.run.assert_not_called()
    def test_identity_change_during_query(self):
        w=self.make()
        def changed(*_):
            self.inventory=inv(P,replace(Q,diskseq=999))
            return Reading("active_idle","ok",VALUES)
        self.runner.run.side_effect=changed
        with self.assertRaises(MountError):w.tick()
        self.assertEqual(self.runner.run.call_count,1)
    def test_timeout_does_not_query_other_disk(self):
        w=self.make();self.runner.run.side_effect=CommandTimeout("timeout")
        with self.assertRaises(CommandTimeout):w.tick()
        self.assertEqual(self.runner.run.call_count,1)
    def test_invalid_mount_before_start(self):
        self.mount_records[-1]["state"]="error"
        with self.assertRaises(MountError):self.make()
        self.runner.run.assert_not_called()
    def test_public_redaction_and_html(self):
        w=self.make();w.tick()
        m=Monitor(CFG,lambda:self.inventory,lambda:self.mount_records[-1],lambda:self.records[-1])
        m.refresh(force=True)
        s=m.view()
        self.assertFalse(s["writes"]);self.assertFalse(s["reads"])
        self.assertEqual(s["roles"][0]["smart_values"],VALUES)
        raw=json.dumps(s)
        for info in (P.uuid,Q.uuid,P.physical_key,"admin secret","smart_diagnostics","binding"):
            self.assertNotIn(info,raw)
        self.assertIn("Schwebende Sektoren",render(s,False).decode())
        self.assertIn("SMART-Messzeit",status_text(s).decode())
        self.assertIn("admin secret",render(m.view(True),True).decode())
    def test_stale_health(self):
        w=self.make();w.tick()
        self.runner.run.return_value=Reading("standby")
        self.advance(3*86400);w.tick()
        state,roles=checked_smart(self.records[-1],CFG,match_pair(P.uuid,Q.uuid,self.inventory),"mounted",self.now)
        self.assertEqual(state,"monitoring")
        self.assertEqual(roles["source"]["smart_level"],"stale")
        self.assertTrue(roles["source"]["smart_stale"])
    def test_invalid_cache_generation(self):
        w=self.make();w.tick()
        r=self.records[-1];r["roles"]["backup"]["binding"]["diskseq"]=999
        state,roles=checked_smart(r,CFG,match_pair(P.uuid,Q.uuid,self.inventory),"mounted",self.now)
        self.assertEqual((state,roles),("unknown",{}))
    def test_no_cache_without_valid_mount(self):
        w=self.make();w.tick()
        self.assertEqual(checked_smart(self.records[-1],CFG,match_pair(P.uuid,Q.uuid,self.inventory),"error",self.now),("unknown",{}))
if __name__=="__main__":unittest.main()
