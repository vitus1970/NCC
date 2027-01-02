FROM python:3.12-alpine AS smb-entry-build
RUN apk add --no-cache build-base
COPY smb_entry.c /tmp/smb_entry.c
RUN cc -O2 -Wall -Wextra -Werror -o /tmp/ncc-smb-entry /tmp/smb_entry.c

FROM python:3.12-alpine
COPY --from=smb-entry-build /tmp/ncc-smb-entry /usr/local/bin/ncc-smb-entry
RUN apk add --no-cache smartmontools rsync tzdata samba-server samba-common-tools samba-client && test -x /usr/sbin/smartctl && test -x /usr/bin/rsync && test -x /usr/sbin/smbd && test -x /usr/bin/smbpasswd && test -x /usr/bin/testparm && addgroup -g 10002 nccshare && adduser -D -H -s /sbin/nologin -u 10002 -G nccshare nccshare
WORKDIR /opt/ncc
COPY app/ /opt/ncc/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Root launcher supervises a private mount/backup worker, and the HTTP
# process which irreversibly drops privileges before listening.
# SMB is optional and separately confined. No FTP, mkfs, fsck or smartd.
CMD ["python3", "/opt/ncc/launcher.py"]
