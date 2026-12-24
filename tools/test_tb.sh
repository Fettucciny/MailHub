#!/bin/bash
# TEST Thunderbird path: MailHub-TestTB (Thunderbird signed in to the GreenMail test server as alice),
# MailHub-TestBridge (API 172.17.0.1:8780, add-on link 172.17.0.1:8781), and MailHub-Test pointed at
# that bridge. Run after tools/test_reset.sh. Never touches MailHub-Thunderbird / MailHub-Bridge.
#   bash tools/test_tb.sh            (re)create the test Thunderbird + bridge + MailHub-Test
cd "$(dirname "$0")/.."
S="ssh -i $HOME/.ssh/deskwidget_unraid -o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile=$HOME/.ssh/deskwidget_known_hosts root@192.168.50.10"
$S "cat > /tmp/mh-tb-user.js" < server/thunderbird-user.js
$S 'set -e
A=/mnt/user/appdata/mailhub
GM=$(docker inspect -f "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}" MailHub-TestMail)
docker rm -f MailHub-TestTB MailHub-TestBridge >/dev/null 2>&1 || true
rm -rf $A/test-tb $A/test-bridge
mkdir -p $A/test-tb/profile/extensions $A/test-bridge
{ cat /tmp/mh-tb-user.js; cat <<EOF
user_pref("mail.accountmanager.accounts", "account1,account2");
user_pref("mail.accountmanager.defaultaccount", "account1");
user_pref("mail.accountmanager.localfoldersserver", "server2");
user_pref("mail.account.account1.identities", "id1");
user_pref("mail.account.account1.server", "server1");
user_pref("mail.account.account2.server", "server2");
user_pref("mail.identity.id1.fullName", "Alice Test");
user_pref("mail.identity.id1.useremail", "alice@test.local");
user_pref("mail.identity.id1.smtpServer", "smtp1");
user_pref("mail.identity.id1.valid", true);
user_pref("mail.identity.id1.fcc_folder", "imap://alice%40test.local@$GM/Sent");
user_pref("mail.identity.id1.archive_folder", "imap://alice%40test.local@$GM/Archive");
user_pref("mail.server.server1.hostname", "$GM");
user_pref("mail.server.server1.port", 3143);
user_pref("mail.server.server1.type", "imap");
user_pref("mail.server.server1.userName", "alice@test.local");
user_pref("mail.server.server1.name", "alice@test.local");
user_pref("mail.server.server1.socketType", 0);
user_pref("mail.server.server1.authMethod", 3);
user_pref("mail.server.server1.login_at_startup", true);
user_pref("mail.server.server2.hostname", "Local Folders");
user_pref("mail.server.server2.type", "none");
user_pref("mail.server.server2.userName", "nobody");
user_pref("mail.server.server2.name", "Local Folders");
user_pref("mail.smtpservers", "smtp1");
user_pref("mail.smtp.defaultserver", "smtp1");
user_pref("mail.smtpserver.smtp1.hostname", "$GM");
user_pref("mail.smtpserver.smtp1.port", 3025);
user_pref("mail.smtpserver.smtp1.username", "alice@test.local");
user_pref("mail.smtpserver.smtp1.authMethod", 1);
user_pref("mail.smtpserver.smtp1.try_ssl", 0);
user_pref("signon.rememberSignons", true);
EOF
} > $A/test-tb/profile/user.js
chown -R 99:100 $A/test-tb $A/test-bridge
docker run -d --name MailHub-TestBridge --net=bridge -l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-test.png -e MAILHUB_EXT_URL=ws://172.17.0.1:8781/ext \
  -p 172.17.0.1:8780:8790 -p 172.17.0.1:8781:8791 -v $A/test-bridge:/data -v $A/test-tb/profile/extensions:/xpi \
  local/mailhub-bridge:latest >/dev/null
sleep 3
docker run -d --name MailHub-TestTB --net=bridge -l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-test.png --shm-size=512m -e USER_ID=99 -e GROUP_ID=100 -e KEEP_APP_RUNNING=1 \
  -e TZ=America/Chicago -v $A/test-tb:/config jlesage/thunderbird:latest >/dev/null
docker rm -f MailHub-Test >/dev/null 2>&1
docker run -d --name MailHub-Test --net=bridge -l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-test.png -e MAILHUB_TEST_INSECURE_HOSTS=172.17.0.1 -e MAILHUB_EMBED_URL=http://172.17.0.1:8794 \
  -e MAILHUB_BRIDGE_URL=http://172.17.0.1:8780 -e MAILHUB_LOG=DEBUG -p 8795:8080 -v $A/test:/data \
  -v $A/testweb:/app/web/test:ro -v $A/test-bridge:/bridge:ro local/mailhub-server:latest >/dev/null
docker exec MailHub-TestTB apk add --no-cache xdotool >/dev/null 2>&1 || echo "xdotool install failed"
echo "test Thunderbird started (GreenMail at $GM)"'
