FROM python:3.12-alpine
RUN apk add --no-cache smartmontools && test -x /usr/sbin/smartctl
WORKDIR /opt/ncc
COPY app/ /opt/ncc/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Root launcher supervises a private read-only mount worker, and the HTTP
# process which irreversibly drops privileges before listening.
# No Samba, FTP, mkfs or fsck services. No smartd process.
CMD ["python3", "/opt/ncc/launcher.py"]
