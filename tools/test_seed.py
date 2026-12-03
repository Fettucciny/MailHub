"""Seeds the GreenMail TEST server (never a real account) with mail for alice@test.local.

Runs inside the MailHub-Test container:  docker exec -i MailHub-Test python - < tools/test_seed.py
"""
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import imapclient

HOST = "172.17.0.1"
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE


def mail(frm, to, subject, body, html=None, when=None, auth=True):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, subject
    m["Date"] = formatdate(when or time.time(), localtime=True)
    m["Message-ID"] = make_msgid(domain="seed.test")
    if auth:
        m["Authentication-Results"] = "mx.test; dkim=pass header.d=x; spf=pass smtp.mailfrom=x; dmarc=pass"
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    return m


s = smtplib.SMTP(HOST, 3025)
now = time.time()
newsletters = ["Weekly digest", "Your order has shipped", "Invoice #4821", "Team meeting notes", "Photos from the trip"]
for i in range(30):
    who = ["Carol Chen <carol@friends.test>", "Shop <orders@shop.test>", "张伟 <zhangwei@qq.test>"][i % 3]
    subj = newsletters[i % 5] + f" ({i})" if i % 3 != 2 else f"周末一起吃饭吗？第{i}次"
    body = "Hi Alice,\n\nHere is the update you asked for.\n\nThanks!" if i % 3 != 2 else "周六晚上有空吗？我们去吃火锅吧。"
    html = None
    if i == 0:
        html = ("<html><body><h2 style='color:#1f6feb'>Weekly digest</h2><p>Hello <b>Alice</b>,</p>"
                "<img src='https://example.com/track.gif' width='1' height='1'>"
                "<script>document.body.style.background='red'</script>"
                "<p><a href='https://example.com'>Read more</a></p></body></html>")
    s.send_message(mail(who, "alice@test.local", subj, body, html, when=now - (30 - i) * 3600))
s.quit()

c = imapclient.IMAPClient(HOST, port=3993, ssl=True, ssl_context=ctx)
c.login("alice@test.local", "alicepw1")
for name in ("Junk", "Sent"):
    if not c.folder_exists(name):
        c.create_folder(name)
junk = [
    mail("WIN BIG <prize@lottery.test>", "alice@test.local", "You won $1,000,000!!! Claim now",
         "Congratulations!!! Click here to claim your prize. Send your bank details.", auth=False),
    mail("Cheap Meds <rx@pharma.test>", "alice@test.local", "Cheap pills, no prescription",
         "Best prices on pills. Order now. Limited offer!!!", auth=False),
    mail("Bob <bob@test.local>", "alice@test.local", "Dinner on Friday?",
         "Hey Alice, are we still on for Friday? - Bob"),  # misfiled real mail: alice has written to bob before
]
for m in junk:
    c.append("Junk", m.as_bytes(), msg_time=None)
sent = mail("Alice <alice@test.local>", "Bob <bob@test.local>", "Hello Bob", "Hi Bob!", when=now - 86400 * 3)
c.append("Sent", sent.as_bytes(), flags=[imapclient.SEEN])
c.logout()
print("seeded")
