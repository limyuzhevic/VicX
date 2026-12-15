#!/bin/bash
# Rebuild the tunnel client if ~/workspace/tools/lt is ever wiped.
set -e
mkdir -p "$HOME/workspace/tools/lt"
cd "$HOME/workspace/tools/lt"
npm install tunnelmole https-proxy-agent --ignore-scripts --no-audit --no-fund
python3 - <<'PY'
import pathlib
p = pathlib.Path("node_modules/tunnelmole/dist/src/websocket/connect.js")
s = p.read_text()
if "HttpsProxyAgent" not in s:
    s = s.replace('import log from "../logging/log.js";',
        'import log from "../logging/log.js";\n'
        'import { HttpsProxyAgent } from "../../../../https-proxy-agent/dist/index.js";')
    s = s.replace("const websocket = new HostipWebSocket(config.hostip.endpoint);",
        "const proxy = process.env.https_proxy || process.env.HTTPS_PROXY;\n"
        "    const websocket = new HostipWebSocket(config.hostip.endpoint, "
        "proxy ? { agent: new HttpsProxyAgent(proxy) } : undefined);")
    p.write_text(s)
print("tunnel client ready")
PY
