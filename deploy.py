"""Deploy MailHub's server side to Unraid: copy server/ over SSH and run server/deploy.sh there.

    python deploy.py [server] [spam] [assistant] [bridge]   (default: server; uses DeskWidget's SSH key)
"""
import os
import subprocess
import sys
import tarfile
import io

HOST = os.environ.get("MAILHUB_HOST", "192.168.50.10")
KEY = os.path.expandvars(r"%USERPROFILE%\.ssh\deskwidget_unraid")
KNOWN = os.path.expandvars(r"%USERPROFILE%\.ssh\deskwidget_known_hosts")
SRC = "/mnt/user/appdata/mailhub/src"
HERE = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000

SSH = ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8",
       "-o", f"UserKnownHostsFile={KNOWN}", f"root@{HOST}"]


def main() -> int:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(os.path.join(HERE, "server"), arcname=".",
                filter=lambda t: None if "__pycache__" in t.name else t)
    targets = " ".join(a for a in sys.argv[1:] if a.isalnum())
    remote = f"rm -rf {SRC} && mkdir -p {SRC} && tar -xzf - -C {SRC} && bash {SRC}/deploy.sh {targets}"
    done = subprocess.run(SSH + [remote], input=buf.getvalue(), creationflags=NO_WINDOW)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
