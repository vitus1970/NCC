"""One-way anonymous pipe: authenticated web may request exactly one fixed job.
Root issues one-use, short-freshness tokens. No paths, commands or secrets in diagnostics.
"""
from __future__ import annotations
import hmac
import os
import re
import secrets
import select
from pathlib import Path
from threading import Lock
from time import monotonic
from mount_state import RUN_DIR, read_state, write_state, fresh

CONTROL_PATH=RUN_DIR/"backup-control.json"
TOKEN_RE=re.compile(r"[a-f0-9]{64}\Z")
COMMANDS={"backup":b"B","fixture":b"T","restore":b"R","policy_test":b"P"}
JOB_BY_COMMAND={b"B":"web",b"T":"fixture",b"R":"restore",b"P":"policy_test"}
MAX_FRAME=67
WEB_GAP=30

def read_control():
    return read_state(CONTROL_PATH)

def publish_control(record):
    write_state(record,CONTROL_PATH)

def inherited_fd():
    value=os.environ.pop("NCC_CONTROL_FD","")
    if not value:
        return None
    fd=int(value)
    if fd<3:
        raise RuntimeError("Ungültiger Auftragskanal.")
    os.set_inheritable(fd,False)
    os.set_blocking(fd,False)
    return fd

def token_valid(value):
    return isinstance(value,str) and TOKEN_RE.fullmatch(value) is not None

class Inbox:
    """Root worker endpoint. Queue only in RAM, one token per idle period."""
    def __init__(self, fd, publisher=publish_control, clock=monotonic):
        self.fd=fd
        self.publisher=publisher
        self.clock=clock
        self.token=None
        self.cool_until=0
        self.buf=b""
        self.last_publish=-1e9
        self.closed=False

    def pause(self):
        self.token=None
        self.publisher({"ready":False,"heartbeat_mono":self.clock()})

    def offer(self):
        if self.closed or self.clock()<self.cool_until:
            if self.token:
                self.pause()
            return
        if self.token is None:
            self.token=secrets.token_hex(32)
        if self.clock()-self.last_publish>=1:
            self.publisher({"ready":True,"token":self.token,"heartbeat_mono":self.clock()})
            self.last_publish=self.clock()

    def pending(self):
        return not self.closed and bool(select.select([self.fd],[],[],0)[0])

    def take(self):
        # Bytes are bounded by pipe capacity. An invalid frame cannot cause I/O.
        chosen=None
        for _ in range(16):
            try:
                payload=os.read(self.fd,4096)
            except BlockingIOError:
                break
            if not payload:
                self.closed=True
                self.pause()
                break
            self.buf+=payload
            parts=self.buf.split(b"\n")
            self.buf=parts.pop()
            if len(self.buf)>MAX_FRAME:
                self.buf=b""
                self.pause()
            for frame in parts:
                if len(frame)!=MAX_FRAME-1 or frame[1:2]!=b" " or not self.token:
                    continue
                try:
                    value=frame[2:].decode("ascii")
                except UnicodeError:
                    continue
                if not token_valid(value) or not hmac.compare_digest(value,self.token):
                    continue
                if frame[:1] not in COMMANDS.values():
                    continue
                chosen=JOB_BY_COMMAND[frame[:1]]
                self.cool_until=self.clock()+WEB_GAP
                self.pause()
        return chosen

class WebControl:
    """Unprivileged HTTP endpoint; rate-limit secrets and duplicate submissions."""
    def __init__(self, fd, password, reader=read_control, clock=monotonic):
        self.fd=fd
        self.password=password.encode("utf-8")
        self.reader=reader
        self.clock=clock
        self.lock=Lock()
        self.sent=None
        self.failures=[]

    def available(self):
        if self.fd is None or not self.password:
            return None
        record=self.reader()
        token=record.get("token")
        if (record.get("ready") is True and token_valid(token)
                and fresh(record.get("heartbeat_mono"),self.clock(),20)
                and token!=self.sent):
            return token
        return None

    def submit(self, kind, token, password):
        with self.lock:
            now=self.clock()
            self.failures=[t for t in self.failures if now-t<60]
            if len(self.failures)>=5:
                return 429
            if not hmac.compare_digest(password.encode("utf-8"),self.password):
                self.failures.append(now)
                return 403
            expected=self.available()
            if kind not in COMMANDS or not expected or not token_valid(token) or not hmac.compare_digest(token,expected):
                return 409
            try:
                frame=COMMANDS[kind]+b" "+token.encode("ascii")+b"\n"
                if os.write(self.fd,frame)!=len(frame):
                    return 503
            except OSError:
                return 503
            self.sent=token
            return 202
