// VicX stable ngrok runner (repo copy): SDK -> local TLS MITM relay
// (mitm.js) -> egress proxy -> ngrok static dev domain.
// Writes data/tunnel-url.txt + deploy-vercel/vercel.json rewrite.
// Heartbeat file for watchdog; self-exit if session dead (wrapper restarts).
// Token from data/secrets.json ngrok_authtoken, never printed.
const ngrok = require('@ngrok/ngrok');
const fs = require('fs'), path = require('path');
const APP = path.join(__dirname, '..', '..');
const DATA = process.env.VICX_DATA_DIR || path.join(APP, 'data');
const CERTS = process.env.MITM_CERTS || path.join(__dirname, 'certs');
const MITM_PORT = process.env.MITM_PORT || '18444';
const secrets = JSON.parse(fs.readFileSync(path.join(DATA, 'secrets.json'), 'utf8'));
const token = secrets.ngrok_authtoken || secrets.NGROK_AUTHTOKEN;
if (!token) { console.error('no ngrok_authtoken in secrets'); process.exit(2); }
let lastHeartbeat = Date.now(); let everBeat = false;
function beat() {
  lastHeartbeat = Date.now();
  try { fs.writeFileSync(path.join(DATA, 'ngrok-heartbeat.txt'), String(lastHeartbeat) + '\n'); } catch (e) {}
}
(async () => {
  const session = await new ngrok.SessionBuilder()
    .authtoken(token)
    .serverAddr('127.0.0.1:' + MITM_PORT)
    .caCert(fs.readFileSync(path.join(CERTS, 'ca-cert.pem')))
    .reconnectBackoff(500, 5000)
    .handleDisconnection((addr, err) => {
      console.log('NGROK_DISCONNECTED', addr, String(err).slice(0, 200));
      return true; // always reconnect
    })
    .handleHeartbeat(() => { everBeat = true; beat(); })
    .connect();
  beat();
  const listener = await session.httpEndpoint().listen();
  const url = listener.url();
  console.log('NGROK_URL ' + url);
  fs.writeFileSync(path.join(DATA, 'tunnel-url.txt'), url + '\n');
  const p = path.join(APP, 'deploy-vercel', 'vercel.json');
  const vj = JSON.parse(fs.readFileSync(p, 'utf8'));
  for (const r of vj.rewrites) if (r.source.startsWith('/api')) r.destination = url + '/api/:path*';
  fs.writeFileSync(p, JSON.stringify(vj, null, 2) + '\n');
  beat();
  setInterval(() => {
    if (everBeat && Date.now() - lastHeartbeat > 60000) {
      console.error('ERR no ngrok heartbeat for 60s, exiting for restart');
      process.exit(1);
    }
  }, 5000);
  console.log('forwarding to 127.0.0.1:8765');
  await listener.forward('127.0.0.1:8765');
  console.error('ERR forward ended, exiting for restart');
  process.exit(1);
})().catch(e => { console.error('ERR', e.message); process.exit(1); });
