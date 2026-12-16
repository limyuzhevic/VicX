import os, sys, json, tempfile, threading
os.environ['VICX_DATA_DIR'] = tempfile.mkdtemp(prefix='vicx-mail-test-')  # isolate from real saved keys
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
# mock Resend
got = {}
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        got['auth'] = self.headers.get('Authorization')
        got['body'] = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers()
        self.wfile.write(b'{"id":"mock1"}')
    def log_message(self, *a): pass
srv = HTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ['VICX_RESEND_BASE'] = f'http://127.0.0.1:{srv.server_address[1]}'
os.environ['RESEND_API_KEY'] = 're_test_mock'
os.environ['VICX_MAIL_FROM'] = 'VicX <codes@test.dev>'
import features
assert features.mail_configured()
ok, method = features.send_verification_email('a@b.com', 'tester', '123456')
assert ok and method == 'resend', (ok, method)
assert got['auth'] == 'Bearer re_test_mock'
assert got['body']['to'] == ['a@b.com'] and '123456' in got['body']['text']
assert got['body']['from'] == 'VicX <codes@test.dev>'
print('resend mock OK')
ok, msg = features.test_mail('owner@test.dev')
assert ok and 'Test email sent to owner@test.dev via resend' in msg, (ok, msg)
assert got['body']['to'] == ['owner@test.dev'] and 'test email' in got['body']['subject'].lower()
print('test_mail actually sends OK')
# SMTP mock
del os.environ['RESEND_API_KEY']
sent = {}
import smtplib
class FakeSMTP:
    def __init__(self, host, port, timeout=None): sent['host']=host; sent['port']=port
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def starttls(self): sent['tls']=True
    def login(self, u, p): sent['user']=u
    def send_message(self, m): sent['to']=m['To']; sent['body']=m.get_content()
smtplib.SMTP = FakeSMTP
os.environ.update(SMTP_HOST='smtp.test', SMTP_PORT='587', SMTP_USER='me@test.dev', SMTP_PASSWORD='apppw')
ok, method = features.send_verification_email('x@y.com', 'bob', '654321')
assert ok and method == 'smtp' and sent['tls'] and sent['to']=='x@y.com' and '654321' in sent['body'], (ok, method, sent)
print('smtp mock OK')
# fallback not configured
for k in ('SMTP_HOST','SMTP_USER','SMTP_PASSWORD'): del os.environ[k]
assert not features.mail_configured()
ok, why = features.send_verification_email('x@y.com','bob','111111')
assert not ok
st = features.secrets_status()
assert 're_test_mock' not in json.dumps(st) and 'apppw' not in json.dumps(st)
print('fallback + no leak OK')
print('ALL DIRECT MAIL TESTS PASSED')
