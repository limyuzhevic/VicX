// TLS MITM relay for ngrok SDK (repo copy; setup.sh generates certs).
// SDK -> TLS(127.0.0.1:MITM_PORT, self-signed, caCert) -> plaintext pipe
// -> TLS via egress proxy CONNECT to connect.ngrok-agent.com:443.
// NOTE: upstream chain verification is off because ngrok's server sends
// an incomplete chain and the egress proxy intercepts TLS (verified
// 2026-12-16: rejectUnauthorized:true fails "unable to get local issuer
// certificate" even with the proxy CA bundle). Mitigation: fixed host via
// egress proxy + peer-cert hostname (SAN/CN) check below; relay
// listens on 127.0.0.1 only. Pinning the intermediate CA was rejected:
// cert rotation would kill the tunnel (resilience > that check here).
const tls = require('tls'), net = require('net'), fs = require('fs'), path = require('path');
const PORT = Number(process.env.MITM_PORT || 18444);
const CERTS = process.env.MITM_CERTS || path.join(__dirname, 'certs');
if (!process.env.https_proxy) { console.error('https_proxy not set'); process.exit(2); }
const proxy = new URL(process.env.https_proxy);
// Credentials optional: systemd units use the unauthenticated egress
// proxy (verified 2026-12-17); only send Proxy-Authorization if the
// proxy URL actually carries a username.
const auth = proxy.username
  ? Buffer.from(decodeURIComponent(proxy.username) + ':' + decodeURIComponent(proxy.password)).toString('base64')
  : null;
function certMatchesHost(cert, host) {
  const san = (cert && cert.subjectaltname) || '';
  if (san.split(',').some(s => s.trim() === 'DNS:' + host)) return true;
  return !!(cert && cert.subject && cert.subject.CN === host);
}
const server = tls.createServer({
  key: fs.readFileSync(path.join(CERTS, 'mitm-key.pem')),
  cert: fs.readFileSync(path.join(CERTS, 'mitm-cert.pem')),
  ALPNProtocols: ['h2', 'http/1.1'],
}, client => {
  client.setKeepAlive(true, 10000); client.setNoDelay(true);
  const pending = []; let upTls = null, pendingBytes = 0;
  client.on('data', d => {
    if (upTls) { upTls.write(d); return; }
    pendingBytes += d.length;
    if (pendingBytes > 4 * 1024 * 1024) { client.destroy(); return; }
    pending.push(d);
  });
  const up = net.connect(Number(proxy.port), proxy.hostname, () => {
    up.setKeepAlive(true, 10000); up.setNoDelay(true);
    up.write(`CONNECT connect.ngrok-agent.com:443 HTTP/1.1\r\nHost: connect.ngrok-agent.com:443\r\n${auth ? `Proxy-Authorization: Basic ${auth}\r\n` : ''}Proxy-Connection: Keep-Alive\r\n\r\n`);
  });
  up.setTimeout(30000, () => { if (!upTls) { client.destroy(); up.destroy(); } });
  let buf = Buffer.alloc(0), ready = false;
  up.on('data', d => {
    if (ready) return;
    buf = Buffer.concat([buf, d]);
    const i = buf.indexOf('\r\n\r\n');
    if (i >= 0 && !buf.slice(0, i).includes('200')) { console.log('proxy CONNECT rejected'); client.destroy(); up.destroy(); return; }
    if (i >= 0) {
      ready = true;
      up.removeAllListeners('data');
      upTls = tls.connect({ socket: up, servername: 'connect.ngrok-agent.com', rejectUnauthorized: false }, () => {
        if (!certMatchesHost(upTls.getPeerCertificate(), 'connect.ngrok-agent.com')) {
          console.log('upstream cert hostname mismatch, dropping');
          upTls.destroy(); client.destroy(); return;
        }
        upTls.setKeepAlive(true, 10000); upTls.setNoDelay(true);
        for (const p of pending) upTls.write(p);
        pending.length = 0;
      });
      upTls.on('data', d2 => client.write(d2));
      upTls.on('error', e => { console.log('upTls err', e.message); client.destroy(); });
      upTls.on('end', () => client.end());
    }
  });
  up.on('error', e => { console.log('up err', e.message); client.destroy(); });
  client.on('error', () => { if (upTls) upTls.destroy(); up.destroy(); });
  client.on('end', () => { if (upTls) upTls.end(); });
});
server.listen(PORT, '127.0.0.1', () => console.log('mitm up on 127.0.0.1:' + PORT));
server.on('tlsClientError', e => console.log('tlsClientError', e.message));
