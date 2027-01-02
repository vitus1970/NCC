"""HA Supervisor TZ display only; all persistent timestamps remain UTC."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import logging
import os

def zone_name():
    name=os.environ.get("TZ","UTC")
    if not name or len(name)>128 or name.startswith("/") or ".." in name:
        return "UTC"
    try:
        ZoneInfo(name)
        return name
    except (ZoneInfoNotFoundError,ValueError,OSError):
        return "UTC"

def local_time(value, *, seconds=True, iso=True):
    try:
        stamp=datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return "Nicht bestätigt"
        stamp=stamp.astimezone(ZoneInfo(zone_name()))
        if iso:
            return stamp.isoformat(timespec="seconds")
        return stamp.strftime("%d.%m.%Y %H:%M:%S %Z (UTC%z)" if seconds else "%d.%m.%Y %H:%M %Z (UTC%z)")
    except (TypeError,ValueError,OverflowError):
        return "Nicht bestätigt"

class LocalFormatter(logging.Formatter):
    def formatTime(self,record,datefmt=None):
        d=datetime.fromtimestamp(record.created,ZoneInfo(zone_name()))
        return d.isoformat(timespec="milliseconds")

def setup_logging(component):
    handler=logging.StreamHandler()
    handler.setFormatter(LocalFormatter("%(asctime)s ["+component+"] %(message)s"))
    logging.basicConfig(level=logging.INFO,handlers=[handler],force=True)
