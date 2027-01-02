"""Regression tests for the narrowly scoped web control and isolated fixture."""
import os
import sys
import json
import logging
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from http.client import HTTPConnection
from threading import Thread
from urllib.parse import urlencode
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from localtime import local_time, zone_name, LocalFormatter
from web_control import Inbox, WebControl, inherited_fd
from main import BoundedHTTPServer, handler_factory
from status import Config, Monitor
from backup import make_snapshot, run_rsync
from fixture import fixture_run
from backup_job import Controller
import test_backup as old
from test_status_http import mock_inventory, A, B

PASSWORD="a-long-test-password"
class LocalTimeTests(unittest.TestCase):
    def test_winter_summer(self):
        with patch.dict(os.environ,{"TZ":"Europe/Berlin"}):
            self.assertEqual(local_time("2027-01-02T07:53:46+00:00"),"2027-01-02T08:53:46+01:00")
            self.assertEqual(local_time("2027-07-02T07:53:46+00:00"),"2027-07-02T09:53:46+02:00")
            row=logging.LogRecord("ncc",20,"",1,"test",(),None)
            row.created=1798876426.0
            self.assertTrue(LocalFormatter().formatTime(row).endswith("+01:00"))
    def test_invalid_timezone(self):
        with patch.dict(os.environ,{"TZ":"../../etc/passwd"}):
            self.assertEqual(zone_name(),"UTC")
            self.assertEqual(local_time("2027-01-02T07:53:46+00:00"),"2027-01-02T07:53:46+00:00")
    def test_invalid_timestamp(self):
        self.assertEqual(local_time("2027-01-02T07:53:46"),"Nicht bestätigt")

class PipeTests(unittest.TestCase):
    def setUp(self):
        self.r,self.w=os.pipe2(os.O_NONBLOCK|os.O_CLOEXEC)
        self.addCleanup(os.close,self.r);self.addCleanup(os.close,self.w)
        self.now=100.
        self.record={}
        self.inbox=Inbox(self.r,self.publish,lambda:self.now)
        self.web=WebControl(self.w,PASSWORD,lambda:self.record,lambda:self.now)
        self.inbox.offer()
        self.token=self.web.available()
    def publish(self,data):
        self.record=data
    def test_one_use(self):
        self.assertEqual(self.web.submit("backup",self.token,PASSWORD),202)
        self.assertEqual(self.web.submit("fixture",self.token,PASSWORD),409)
        os.write(self.w,b"B "+self.token.encode()+b"\n")
        self.assertEqual(self.inbox.take(),"web")
        self.assertIsNone(self.web.available())
        self.now+=31;self.inbox.offer()
        self.assertNotEqual(self.web.available(),self.token)
        os.write(self.w,b"T "+self.token.encode()+b"\n")
        self.assertIsNone(self.inbox.take())
    def test_fixture(self):
        self.assertEqual(self.web.submit("fixture",self.token,PASSWORD),202)
        self.assertEqual(self.inbox.take(),"fixture")
    def test_unknown_command_and_token(self):
        os.write(self.w,b"X "+self.token.encode()+b"\nB "+b"0"*64+b"\n")
        self.assertIsNone(self.inbox.take())
        self.assertEqual(self.web.submit("shell",self.token,PASSWORD),409)
    def test_stale_and_busy(self):
        self.now+=21
        self.assertEqual(self.web.submit("backup",self.token,PASSWORD),409)
        self.inbox.pause()
        self.assertIsNone(self.web.available())
    def test_rate_limit(self):
        for _ in range(5):self.assertEqual(self.web.submit("backup",self.token,"wrong"),403)
        self.assertEqual(self.web.submit("backup",self.token,PASSWORD),429)
        self.now+=61;self.inbox.offer()
        self.assertEqual(self.web.submit("backup",self.token,PASSWORD),202)
    def test_inheritance_disabled(self):
        os.set_inheritable(self.r,True)
        with patch.dict(os.environ,{"NCC_CONTROL_FD":str(self.r)}):
            self.assertEqual(inherited_fd(),self.r)
            self.assertFalse(os.get_inheritable(self.r))
            self.assertNotIn("NCC_CONTROL_FD",os.environ)

class HTTPTests(unittest.TestCase):
    setUp=PipeTests.setUp
    publish=PipeTests.publish
    def server(self,admin,demo=False):
        monitor=Monitor(Config(A,B,backup_enabled=True,backup_web_password=PASSWORD),mock_inventory)
        monitor.refresh(force=True)
        s=BoundedHTTPServer(("127.0.0.1",0),handler_factory(admin=admin,demo=demo,monitor=monitor,control=self.web))
        Thread(target=s.serve_forever,kwargs={"poll_interval":0.01},daemon=True).start()
        self.addCleanup(s.server_close);self.addCleanup(s.shutdown)
        return s.server_address[1]
    def request(self,port,path="/",body=None,headers=None):
        c=HTTPConnection("127.0.0.1",port,timeout=3)
        try:
            c.request("POST" if body is not None else "GET",path,body=body,
                      headers={"Content-Type":"application/x-www-form-urlencoded"}|(headers or {}))
            r=c.getresponse()
            return r.status,dict(r.getheaders()),r.read()
        finally:c.close()
    def body(self,password=PASSWORD,token=None):
        return urlencode({"token":token or self.token,"password":password})
    def test_web_request_and_no_diagnostic_secret(self):
        with patch("main.INGRESS_PEER","127.0.0.1"):
            port=self.server(True)
            html=self.request(port)[2]
            self.assertIn(self.token.encode(),html)
            self.assertNotIn(PASSWORD.encode(),html)
            self.assertIn(b"Testdatei-Lauf starten",html)
            diag=self.request(port,"/diagnostics.json")[2]
            self.assertNotIn(self.token.encode(),diag)
            self.assertNotIn(PASSWORD.encode(),diag)
            response=self.request(port,"/backup/test",self.body())
            self.assertEqual(response[:2][0],303)
            self.assertEqual(response[1]["Location"],"../?requested=1")
            self.assertEqual(self.inbox.take(),"fixture")
    def test_no_public_or_direct_post(self):
        public=self.server(False)
        self.assertNotIn(self.token.encode(),self.request(public)[2])
        self.assertEqual(self.request(public,"/backup/start",self.body())[0],405)
        self.assertEqual(self.request(self.server(True),"/backup/start",self.body())[0],403)
        self.assertEqual(self.request(self.server(True,True),"/backup/start",self.body())[0],405)
        self.assertFalse(self.inbox.pending())
    def test_reject_invalid_requests(self):
        with patch("main.INGRESS_PEER","127.0.0.1"):
            port=self.server(True)
            self.assertEqual(self.request(port,"/backup/start",self.body("wrong"))[0],403)
            self.assertEqual(self.request(port,"/backup/start",self.body(token="0"*64))[0],409)
            self.assertEqual(self.request(port,"/backup/start",self.body(),{"Sec-Fetch-Site":"cross-site"})[0],400)
            self.assertEqual(self.request(port,"/backup/start",self.body()+"&path=/")[0],400)
            self.assertEqual(self.request(port,"/backup/start","x"*1025)[0],413)
            self.assertFalse(self.inbox.pending())

class FixtureTests(unittest.TestCase):
    def test_config(self):
        self.assertEqual(Config.from_dict({}).backup_web_password,"")
        self.assertTrue(Config.from_dict({"backup_web_password":"short"}).error)
        self.assertTrue(Config.from_dict({"backup_web_password":"x"*12+"\ud800"}).error)
        self.assertFalse(Config.from_dict({"backup_web_password":PASSWORD}).error)
        self.assertNotIn(PASSWORD,repr(Config.from_dict({"backup_web_password":PASSWORD})))
    @unittest.skipUnless(Path("/usr/bin/rsync").is_file(),"real rsync installed in CI image")
    def test_actual_two_generation_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);dst=root/"dst";dst.mkdir()
            source_archive=dst/"NCC_Backup"/("source-"+A)
            source_archive.mkdir(parents=True,mode=0o700)
            source_archive.parent.chmod(0o700)
            sentinel=source_archive/"unberuehrt";sentinel.write_text("unchanged")
            def snap(*args,**kwargs):
                def real(s,t,p,g,pr):run_rsync(s,t,p,g,pr,restrict=False)
                return make_snapshot(*args,**kwargs,copier=real,syncer=lambda _:None)
            result=fixture_run(dst,A,lambda:None,lambda *_:None,lambda:None,snapshot=snap,tmp_root=d)
            self.assertEqual(result["files"],6)
            self.assertEqual(result["verified_files"],6)
            self.assertTrue(result["unchanged_linked"] and result["changed_retained"] and result["deleted_retained"])
            self.assertEqual(sentinel.read_text(),"unchanged")
            self.assertEqual(list(root.glob("fixture-*")),[])
            self.assertEqual(len(list(dst.glob("NCC_Backup/fixture-*/snapshot-*"))),2)

class ControllerTests(unittest.TestCase):
    setUp=old.ControllerTests.setUp
    controller=old.ControllerTests.controller
    def test_fixture_preserves_real_snapshot_and_schedule(self):
        self.worker.config=replace(old.NEW,backup_web_password=PASSWORD)
        c=self.controller();c.run("manual")
        last=c.data["last_success"].copy();attempt=c.data["attempt_epoch"]
        f=Mock(return_value={"files":6,"bytes":2097200,"verified_files":6})
        c.fixture=f
        c.run("fixture")
        self.assertEqual(c.data["state"],"success")
        self.assertEqual(c.data["last_success"],last)
        self.assertEqual(c.data["attempt_epoch"],attempt)
        self.assertIn("duration_seconds",c.data["last_fixture_success"])
        f.assert_called_once()
        self.assertEqual(self.snapshot.call_count,1)
    def test_test_fixture_blocked_bad_backup(self):
        self.worker.config=replace(old.NEW,backup_web_password=PASSWORD)
        self.runner.run.side_effect=[self.runner.run.return_value,old.Reading("active_idle","critical")]
        c=self.controller();c.fixture=Mock()
        c.run("fixture")
        c.fixture.assert_not_called()
        self.worker.switch_backup.assert_not_called()
        self.assertEqual(c.data["state"],"blocked")
    def test_web_disabled_without_password(self):
        c=self.controller()
        with self.assertRaises(ValueError):c.run("web")
        self.worker.switch_backup.assert_not_called()


    def test_pipe_to_controller_poll(self):
        from contextlib import nullcontext
        self.worker.config=replace(old.NEW,backup_request_id=0,backup_web_password=PASSWORD)
        r,w=os.pipe2(os.O_NONBLOCK|os.O_CLOEXEC)
        try:
            records=[]
            inbox=Inbox(r,records.append)
            c=self.controller()
            c.inbox=inbox
            c.poll()
            web=WebControl(w,PASSWORD,lambda:records[-1])
            self.assertEqual(web.submit("backup",web.available(),PASSWORD),202)
            with patch("backup_job.hardware_lock",return_value=nullcontext(True)):
                c.poll()
            self.assertEqual(c.data["kind"],"web")
            self.assertEqual(c.data["state"],"success")
            self.assertIsNone(web.available())
            self.worker.switch_backup.assert_any_call(False)
        finally:
            os.close(r);os.close(w)
