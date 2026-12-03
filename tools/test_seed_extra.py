"""Adds one rich HTML message (inline image + attachment) to the GreenMail TEST inbox of alice@test.local."""
import base64
import smtplib
from email.message import EmailMessage
from email.utils import make_msgid

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR4nGP4z8CAFWEXHbQSACj/P8Fu7N9hAAAAAElFTkSuQmCC")
m = EmailMessage()
m["From"], m["To"], m["Subject"] = "Chase <alerts@bank.test>", "alice@test.local", "Your statement is ready"
m["Authentication-Results"] = "mx.test; dkim=pass; spf=pass; dmarc=pass"
cid = make_msgid(domain="bank.test")
m.set_content("Your statement is ready.")
m.add_alternative(f"""<html><head><style>.hero{{background:#117aca;color:#fff;padding:24px;font:600 22px Arial}}
td{{font:14px Arial;padding:8px}}</style></head><body style="margin:0">
<div class="hero">Your statement is ready</div>
<table width="100%"><tr><td><img src="cid:{cid[1:-1]}" width="64" height="64" style="image-rendering:pixelated"></td>
<td>Hello Alice,<br>Your December statement for account ending 1234 is now available.<br><br>
<a href="https://example.com/statement" style="background:#117aca;color:#fff;padding:10px 16px;text-decoration:none;border-radius:4px">View statement</a></td></tr></table>
<p style="color:#666;font:12px Arial;padding:0 8px">This is a test message.</p></body></html>""", subtype="html")
m.get_payload()[1].add_related(PNG, "image", "png", cid=cid)
m.add_attachment(b"%PDF-1.4 test", maintype="application", subtype="pdf", filename="statement.pdf")
s = smtplib.SMTP("172.17.0.1", 3025)
s.send_message(m)
s.quit()
print("extra seeded")
