FROM python:3.12-alpine
RUN apk add --no-cache smartmontools rsync tzdata && test -x /usr/sbin/smartctl && test -x /usr/bin/rsync
WORKDIR /opt/ncc
COPY app/ /opt/ncc/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Root launcher supervises a private mount/backup worker, and the HTTP
# process which irreversibly drops privileges before listening.
# No Samba, FTP, mkfs or fsck services. No smartd process.
CMD ["python3", "/opt/ncc/launcher.py"]
