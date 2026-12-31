#!/usr/bin/env node
// Minimal keep-alive HTTP echo server (node:http) used as the Node baseline in bench/e2e.py.
// Any path -> JSON {"ok":true,"echo":"<url>","upstream":"node"} with status 200.
const http = require("node:http");
const port = Number(process.argv[2] || 8116);
const server = http.createServer((req, res) => {
  let body = "";
  req.on("data", (c) => { body += c; });
  req.on("end", () => {
    const payload = JSON.stringify({ ok: true, echo: req.url + body, upstream: "node" });
    res.writeHead(200, {
      "Content-Type": "application/json",
      "Content-Length": Buffer.byteLength(payload),
    });
    res.end(payload);
  });
});
server.keepAliveTimeout = 65000;
server.on("connection", (s) => s.setNoDelay(true));
server.listen(port, "127.0.0.1", () => {
  console.error(`node echo listening on http://127.0.0.1:${port}`);
});
