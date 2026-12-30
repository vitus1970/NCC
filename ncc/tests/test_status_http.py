import sys
import json
import unittest
from pathlib import Path
from http.client import HTTPConnection
from threading import Thread
from dataclasses import replace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from status import Config, Monitor, demo_view
from dashboard import render
from main import BoundedHTTPServer, handler_factory
from inventory import Inventory, Partition

A='11111111-1111-4111-8111-111111111111'
B='22222222-2222-4222-8222-222222222222'

def mock_inventory():
    return Inventory((
        Partition('sda1','8:1','usb-a','sda',A,'ext4',True,2_000_000_000_000,'<script>evil</script>','',True),
        Partition('sdb1','8:17','usb-b','sdb',B,'ext4',True,2_000_000_000_000,'TEST','',True)
    ),True,True,())

class StatusTests(unittest.TestCase):
    def setUp(self):
        self.calls=0
        def scanner():
            self.calls+=1
            return mock_inventory()
        self.m=Monitor(Config(A,B),scanner)
        self.m.refresh(force=True)
    def test_real_never_opens_writes(self):
        v=self.m.view(True)
        self.assertFalse(v['writes'])
        self.assertFalse(v['reads'])
        self.assertFalse(v['real_file_services'])
        self.assertIsNone(v['roles'][0]['free_bytes'])
        self.assertIsNone(v['roles'][0]['total_bytes'])
    def test_public_excludes_identifiers(self):
        s=json.dumps(self.m.view())
        for secret in (A,B,'usb-a','sda1','inventory','expected','<script>'):
            self.assertNotIn(secret,s)
    def test_cache(self):
        for _ in range(50):
            self.m.view()
        self.assertEqual(self.calls,1)
        self.assertFalse(self.m.refresh())
        self.assertEqual(self.calls,1)
    def test_escaped_hardware_metadata(self):
        html=render(self.m.view(True),True).decode()
        self.assertNotIn('<script>evil</script>',html)
        self.assertIn('&lt;script&gt;evil&lt;/script&gt;',html)
    def test_no_fake_capacity(self):
        self.assertIn('Freier Speicherplatz nicht gemessen',render(self.m.view(),False).decode())
    def test_simulations(self):
        for name, mode in [('normal','read_write'),('standby','read_write'),('backup','read_only'),
                          ('source','offline'),('full','read_only'),('recovery','recovering')]:
            with self.subTest(name=name):
                v=demo_view(name)
                self.assertTrue(v['demo'])
                self.assertEqual(v['mode'],mode)
                self.assertEqual(v['writes'],mode=='read_write')
                self.assertIn('Simulation:',render(v,False).decode())
    def test_bad_config(self):
        self.assertTrue(Config.from_dict({'public_status_enabled':'true'}).error)
        self.assertTrue(Config.from_dict({'scan_interval_minutes':True}).error)
        self.assertTrue(Config.from_dict({'scan_interval_minutes':0}).error)
    def test_failed_scan(self):
        def fail():
            raise OSError('simulated')
        m=Monitor(Config(A,B),fail)
        with self.assertLogs(level='ERROR'):
            m.refresh(force=True)
        self.assertFalse(m.view(True)['sysfs_ok'])
        self.assertFalse(m.view()['writes'])

class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.monitor=Monitor(Config(A,B),mock_inventory)
        self.monitor.refresh(force=True)
    def server(self, admin, demo=False):
        server=BoundedHTTPServer(('127.0.0.1',0),handler_factory(admin=admin,demo=demo,monitor=self.monitor))
        thread=Thread(target=server.serve_forever,kwargs={'poll_interval':0.01},daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]
    def get(self,port,path='/',method='GET',headers=None):
        c=HTTPConnection('127.0.0.1',port,timeout=3)
        try:
            c.request(method,path,headers=headers or {})
            r=c.getresponse()
            return r.status,dict(r.getheaders()),r.read()
        finally:
            c.close()
    def test_public_status(self):
        port=self.server(False)
        code,headers,body=self.get(port,'/api/status')
        self.assertEqual(code,200)
        self.assertFalse(json.loads(body)['writes'])
        self.assertNotIn(A.encode(),body)
        self.assertEqual(headers['Cache-Control'],'no-store')
    def test_public_admin_routes_forbidden(self):
        port=self.server(False)
        self.assertEqual(self.get(port,'/diagnostics.json')[0],404)
        self.assertEqual(self.get(port,'/refresh','POST')[0],405)
    def test_direct_admin_forbidden(self):
        port=self.server(True)
        self.assertEqual(self.get(port)[0],403)
        self.assertEqual(self.get(port,'/diagnostics.json',headers={'X-Forwarded-For':'172.30.32.2'})[0],403)
    def test_demo_loopback_admin(self):
        port=self.server(True,True)
        code,headers,body=self.get(port,'/diagnostics.json?scenario=backup')
        self.assertEqual(code,200)
        self.assertEqual(json.loads(body)['mode'],'read_only')
    def test_status_text(self):
        port=self.server(False,True)
        code,headers,body=self.get(port,'/status.txt?scenario=full')
        self.assertEqual(code,200)
        self.assertIn('Schreibzugriff: gesperrt',body.decode())
        self.assertIn('SIMULATION',body.decode())
    def test_html_head(self):
        port=self.server(False,True)
        code,headers,body=self.get(port,'/?scenario=standby','HEAD')
        self.assertEqual(code,200)
        self.assertEqual(body,b'')
        self.assertGreater(int(headers['Content-Length']),0)
    def test_headers(self):
        code,headers,body=self.get(self.server(False,True))
        self.assertEqual(code,200)
        self.assertEqual(headers['X-Content-Type-Options'],'nosniff')
        self.assertIn("default-src 'none'",headers['Content-Security-Policy'])
        self.assertNotIn('https://',body.decode())
    def test_demo_does_not_accept_post(self):
        self.assertEqual(self.get(self.server(True,True),'/refresh','POST')[0],405)

if __name__=='__main__':
    unittest.main()
