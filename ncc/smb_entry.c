/* Fixed confined executable: AppArmor transition first, then NNP, then Samba.
 * No arguments, environment inherited from the mount worker's fixed allowlist. */
#include <sys/prctl.h>
#include <unistd.h>
int main(void) {
    if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0) != 0) return 125;
    execl("/usr/sbin/smbd","smbd","--foreground","--no-process-group",
          "--configfile=/run/ncc-smb/smb.conf","--log-basename=/run/ncc-smb/log",(char *)0);
    return 126;
}
