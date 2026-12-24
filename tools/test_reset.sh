#!/bin/bash
# Recreates the TEST instance (MailHub-Test on :8795) and the GreenMail test server (MailHub-TestMail) with empty data,
# then seeds them. Both are created here, so they can be removed between test sessions.
# Only ever touches the test containers and /mnt/user/appdata/mailhub/test.
cd "$(dirname "$0")/.."
../DeskWidget/.venv/Scripts/python.exe deploy.py test || exit 1   # test the code in this folder, not what's live
S="ssh -i $HOME/.ssh/deskwidget_unraid -o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile=$HOME/.ssh/deskwidget_known_hosts root@192.168.50.10"
$S "mkdir -p /mnt/user/appdata/mailhub/testweb && cd /mnt/user/appdata/mailhub/testweb && tar -xf -" < <(tar -cf - -C tools/testweb .)
$S 'docker rm -f MailHub-Test MailHub-TestMail >/dev/null 2>&1; rm -rf /mnt/user/appdata/mailhub/test/*
mkdir -p /mnt/user/appdata/mailhub/test && chown 99:100 /mnt/user/appdata/mailhub/test
docker run -d --name MailHub-TestMail --net=bridge -l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-testmail.png -e GREENMAIL_OPTS="-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.users=alice:alicepw1@test.local,bob:bobpw123@test.local -Dgreenmail.users.login=email -Dgreenmail.verbose=false"   -p 172.17.0.1:3025:3025 -p 172.17.0.1:3465:3465 -p 172.17.0.1:3993:3993 greenmail/standalone:2.1.2 >/dev/null; sleep 6
docker run -d --name MailHub-Test --net=bridge -l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-test.png -e MAILHUB_TEST_INSECURE_HOSTS=172.17.0.1 -e MAILHUB_EMBED_URL=http://172.17.0.1:8794 \
  -e MAILHUB_LOG=DEBUG -e MAILHUB_APNS_MEMORY=1 -p 8795:8080 -v /mnt/user/appdata/mailhub/test:/data -v /mnt/user/appdata/mailhub/testweb:/app/web/test:ro \
  local/mailhub-server:test >/dev/null; sleep 7'
$S "docker exec -i MailHub-Test python -" < tools/test_seed.py
