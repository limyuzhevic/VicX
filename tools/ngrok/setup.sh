#!/bin/bash
# One-time tunnel setup from a fresh clone: SDK + local MITM certs.
# Certs/keys land in tools/ngrok/certs/ (git-ignored, never commit).
set -e
cd "$(dirname "$0")"
[ -d node_modules/@ngrok ] || npm install --no-audit --no-fund
mkdir -p certs
if [ ! -f certs/ca-cert.pem ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout certs/ca-key.pem -out certs/ca-cert.pem \
    -subj "/CN=VicX MITM CA" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes \
    -keyout certs/mitm-key.pem -out certs/mitm.csr \
    -subj "/CN=127.0.0.1" 2>/dev/null
  printf "subjectAltName=IP:127.0.0.1,DNS:localhost\n" > certs/san.cnf
  openssl x509 -req -in certs/mitm.csr -CA certs/ca-cert.pem \
    -CAkey certs/ca-key.pem -CAcreateserial -days 3650 \
    -extfile certs/san.cnf -out certs/mitm-cert.pem 2>/dev/null
  chmod 600 certs/ca-key.pem certs/mitm-key.pem
  rm -f certs/mitm.csr certs/san.cnf
fi
echo "ngrok tunnel ready: SDK + certs in tools/ngrok/"
