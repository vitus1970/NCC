"""NCC 0.5.0 daemon. Unprivileged HTTP process; no mount or raw block access."""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
from pathlib import Path
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from status import Config, Monitor, demo_view, SCENARIOS
from dashboard import render, status_text
from localtime import setup_logging
from web_control import WebControl, inherited_fd

INGRESS_PEER = "172.30.32.2"
OPTIONS_FILE = Path("/data/options.json")
MAX_OPTIONS = 65536
MAX_CLIENTS = 12


def read_config(path=OPTIONS_FILE) -> Config:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_OPTIONS + 1)
        if len(raw) > MAX_OPTIONS:
            return Config(error="Konfigurationsdatei zu groß.")
        return Config.from_dict(json.loads(raw))
    except (OSError, ValueError):
        return Config(error="Supervisor-Konfiguration nicht lesbar.")


def drop_privileges() -> None:
    if os.getuid() == 0:
        os.setgroups([])
        os.setresgid(10001,10001,10001)
        os.setresuid(10001,10001,10001)
    if any(uid == 0 for uid in os.getresuid()):
        raise RuntimeError("NCC darf nicht als root lauschen.")
    # No future setuid/setcap privilege gain, regardless of inherited bounding set.
    lib = ctypes.CDLL(None, use_errno=True)
    if lib.prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError("no_new_privs konnte nicht aktiviert werden.")
    fields = dict(line.split(":",1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    if any(int(fields[k].strip(),16) != 0 for k in ("CapEff","CapPrm","CapInh","CapAmb")):
        raise RuntimeError("HTTP-Prozess hat unerwartete Linux-Capabilities.")



class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(self, address, handler):
        self._slots = threading.BoundedSemaphore(MAX_CLIENTS)
        super().__init__(address, handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(4)
        return sock, addr

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def handler_factory(*, admin: bool, demo: bool, monitor: Monitor | None,
                    demo_scenario: str = "normal", control: WebControl | None = None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "NCC"
        sys_version = ""

        def log_message(self, fmt, *args):
            # No client addresses, Ingress tokens, or request parameters in logs.
            pass

        def _permitted(self):
            if demo:
                return self.client_address[0] == "127.0.0.1"
            return not admin or self.client_address[0] == INGRESS_PEER

        def _send(self, code, body=b"", content_type="text/plain; charset=utf-8",
                  extra=None, head=False):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            # Ingress may embed the page into the HA origin. No scripts or external resources.
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; "
                             "form-action 'self'; frame-ancestors 'self'; base-uri 'none'")
            self.send_header("Connection", "close")
            if extra:
                for k, v in extra.items():
                    self.send_header(k, v)
            self.end_headers()
            if not head and body:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass

        def _state(self, parsed):
            if demo:
                scenario = parse_qs(parsed.query).get("scenario", [demo_scenario])[0]
                return demo_view(scenario, admin)
            assert monitor is not None
            return monitor.view(admin)

        def _get(self, head=False):
            if not self._permitted():
                return self._send(403, b"Forbidden", head=head)
            if len(self.path) > 2048:
                return self._send(414, b"URI too long", head=head)
            try:
                parsed = urlsplit(self.path)
            except ValueError:
                return self._send(400, b"Invalid request", head=head)
            if parsed.netloc or parsed.scheme:
                return self._send(400, b"Invalid request", head=head)
            if parsed.path == "/healthz":
                return self._send(200, b"alive\n", head=head)
            if parsed.path == "/":
                token=control.available() if control and admin and not demo else None
                requested=admin and not demo and parsed.query=="requested=1"
                return self._send(200, render(self._state(parsed), admin, control_token=token, requested=requested), "text/html; charset=utf-8", head=head)
            if parsed.path == "/status.txt" and not admin:
                return self._send(200, status_text(self._state(parsed)), head=head)
            if parsed.path == "/api/status" and not admin:
                return self._send(200, json.dumps(self._state(parsed), ensure_ascii=False).encode(),
                                  "application/json; charset=utf-8", head=head)
            if parsed.path == "/diagnostics.json" and admin:
                return self._send(200, json.dumps(self._state(parsed), ensure_ascii=False, indent=2).encode(),
                                  "application/json; charset=utf-8",
                                  extra={"Content-Disposition": 'attachment; filename="NCC_Diagnose.json"'}, head=head)
            return self._send(404, b"Not found", head=head)

        def do_GET(self):
            self._get()

        def do_HEAD(self):
            self._get(head=True)

        def do_POST(self):
            if not self._permitted():
                return self._send(403, b"Forbidden")
            if admin and not demo and control and self.path in ("/backup/start","/backup/test","/backup/restore","/backup/policy"):
                return self._backup_post()
            if not admin or demo or self.path != "/refresh":
                return self._send(405, b"Method not allowed")
            # No request input accepted. Refresh reads kernel/udev metadata only.
            if self.headers.get("Transfer-Encoding"):
                return self._send(400, b"Invalid request")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, b"Invalid request")
            if not 0 <= length <= 64:
                return self._send(413, b"Request too large")
            if length:
                self.rfile.read(length)
            assert monitor is not None
            # Keep responsive if a metadata read stalls: the shared cache remains available.
            threading.Thread(target=monitor.refresh, daemon=True).start()
            return self._send(303, extra={"Location": "./"})

        def _backup_post(self):
            if (self.headers.get("Sec-Fetch-Site")=="cross-site"
                    or self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type()!="application/x-www-form-urlencoded"):
                return self._send(400,b"Invalid request")
            try:
                lengths=self.headers.get_all("Content-Length",[])
                if len(lengths)!=1 or not lengths[0].isdigit():
                    raise ValueError()
                length=int(lengths[0])
                if not 1<=length<=1024:
                    return self._send(413,b"Request too large")
                raw=self.rfile.read(length)
                if len(raw)!=length:
                    raise ValueError()
                fields=parse_qs(raw.decode("ascii"),strict_parsing=True,errors="strict",max_num_fields=2,keep_blank_values=True)
                if set(fields)!={"token","password"} or any(len(v)!=1 for v in fields.values()):
                    raise ValueError()
                token,password=fields["token"][0],fields["password"][0]
                if not 1<=len(password)<=128:
                    raise ValueError()
            except (ValueError,UnicodeError,TimeoutError,OSError):
                return self._send(400,b"Invalid request")
            actions={"/backup/start":"backup","/backup/test":"fixture","/backup/restore":"restore","/backup/policy":"policy_test"}
            code=control.submit(actions[self.path],token,password)
            if code==202:
                return self._send(303,extra={"Location":"../?requested=1"})
            messages={403:"Kennwort falsch.",409:"Auftrag nicht verfügbar. Bitte Administration neu laden.",429:"Zu viele Versuche. Bitte eine Minute warten.",503:"Auftragskanal nicht verfügbar."}
            return self._send(code,messages.get(code,"Auftrag abgelehnt.").encode("utf-8"))

        def _deny_method(self):
            return self._send(405 if self._permitted() else 403, b"Method not allowed")

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _deny_method

    return Handler


def main():
    parser = argparse.ArgumentParser(description="NCC – NAS Control Center 0.5.0")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--haos", action="store_true", help="HAOS hardware diagnostics and opt-in backup test")
    group.add_argument("--demo", action="store_true", help="Fictitious data, localhost only")
    parser.add_argument("--scenario", choices=list(SCENARIOS),
                        default="mount")
    parser.add_argument("--admin-port", type=int, default=8099)
    parser.add_argument("--public-port", type=int, default=8098)
    args = parser.parse_args()
    # HA configuration uses the fixed Ingress and optional published status port.
    if args.haos and (args.admin_port != 8099 or args.public_port != 8098):
        parser.error("HAOS ports must remain 8099 and 8098")
    if args.admin_port == args.public_port or not all(1024 <= p <= 65535 for p in (args.admin_port, args.public_port)):
        parser.error("Use two different unprivileged ports")
    setup_logging("NCC")
    fd=inherited_fd() if args.haos else None
    control=None
    monitor = None
    if args.haos:
        config = read_config()
        drop_privileges()
        if fd is not None and config.backup_web_password and not config.error:
            control=WebControl(fd,config.backup_web_password)
        monitor = Monitor(config)
        monitor.start()
        bind = "0.0.0.0"
        public = config.public_status_enabled and not config.error
        logging.info("Webprozess (UID=%s, keine Capabilities): keine Schreib-/Dateidienste.", os.getuid())
    else:
        bind = "127.0.0.1"
        public = True
        logging.info("SIMULATION: keine Hardwarezugriffe, keine Dateifreigaben.")
    servers = []
    stop = threading.Event()
    def halt(*_):
        stop.set()
    signal.signal(signal.SIGTERM, halt)
    signal.signal(signal.SIGINT, halt)
    try:
        for admin, port in [(True, args.admin_port)] + ([(False, args.public_port)] if public else []):
            handler = handler_factory(admin=admin, demo=args.demo, monitor=monitor, demo_scenario=args.scenario, control=control if admin else None)
            server = BoundedHTTPServer((bind, port), handler)
            servers.append(server)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            logging.info("%s: http://%s:%d/", "Administration" if admin else "Benutzerstatus", bind, port)
        stop.wait()
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
        if monitor:
            monitor.close()
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    main()
