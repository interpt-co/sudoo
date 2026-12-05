/**
 * CDP Screencast WebSocket Relay
 *
 * Connects to Chrome's DevTools Protocol, starts a screencast, and broadcasts
 * JPEG frames (as base64) to all connected WebSocket clients on port 6080.
 */

const http = require("http");
const WebSocket = require("ws");

const CDP_HOST = "127.0.0.1";
const CDP_PORT = 9222;
const RELAY_PORT = 6080;
const SCREENCAST_QUALITY = 60;
const SCREENCAST_WIDTH = 1920;
const SCREENCAST_HEIGHT = 1080;

let cdpSocket = null;
let clients = new Set();
let messageId = 1;

function log(msg) {
  console.log(`[screencast-relay] ${msg}`);
}

function getCdpWebSocketUrl() {
  // Connect to a page target (not browser target) — Page.startScreencast is page-level
  return new Promise((resolve, reject) => {
    const req = http.get(`http://${CDP_HOST}:${CDP_PORT}/json`, (res) => {
      let data = "";
      res.on("data", (chunk) => (data += chunk));
      res.on("end", () => {
        try {
          const targets = JSON.parse(data);
          const page = targets.find((t) => t.type === "page");
          if (page && page.webSocketDebuggerUrl) {
            resolve(page.webSocketDebuggerUrl);
          } else {
            reject(new Error("No page target found"));
          }
        } catch (e) {
          reject(e);
        }
      });
    });
    req.on("error", reject);
    req.setTimeout(5000, () => {
      req.destroy();
      reject(new Error("CDP request timed out"));
    });
  });
}

function connectCdp() {
  getCdpWebSocketUrl()
    .then((wsUrl) => {
      log(`Connecting to CDP: ${wsUrl}`);
      cdpSocket = new WebSocket(wsUrl);

      cdpSocket.on("open", () => {
        log("CDP connected, starting screencast");
        // Stop any existing screencast first, then start fresh
        cdpSocket.send(
          JSON.stringify({
            id: messageId++,
            method: "Page.stopScreencast",
          })
        );
        // Bring page to front to ensure visibility
        cdpSocket.send(
          JSON.stringify({
            id: messageId++,
            method: "Page.bringToFront",
          })
        );
        cdpSocket.send(
          JSON.stringify({
            id: messageId++,
            method: "Page.startScreencast",
            params: {
              format: "jpeg",
              quality: SCREENCAST_QUALITY,
              maxWidth: SCREENCAST_WIDTH,
              maxHeight: SCREENCAST_HEIGHT,
              everyNthFrame: 1,
            },
          })
        );
      });

      cdpSocket.on("message", (raw) => {
        try {
          const msg = JSON.parse(raw.toString());
          if (msg.method === "Page.screencastFrame") {
            const { sessionId, data, metadata } = msg.params;
            // ACK the frame so Chrome sends the next one
            cdpSocket.send(
              JSON.stringify({
                id: messageId++,
                method: "Page.screencastFrameAck",
                params: { sessionId },
              })
            );
            // Broadcast frame to all connected frontend clients
            const payload = JSON.stringify({
              type: "frame",
              data: data,
              width: metadata.deviceWidth,
              height: metadata.deviceHeight,
            });
            for (const client of clients) {
              if (client.readyState === WebSocket.OPEN) {
                client.send(payload);
              }
            }
          }
        } catch (e) {
          // Ignore parse errors
        }
      });

      cdpSocket.on("close", () => {
        log("CDP disconnected, reconnecting in 3s...");
        cdpSocket = null;
        setTimeout(connectCdp, 3000);
      });

      cdpSocket.on("error", (err) => {
        log(`CDP error: ${err.message}`);
        if (cdpSocket) {
          cdpSocket.close();
        }
      });
    })
    .catch((err) => {
      log(`Cannot reach Chrome CDP (${err.message}), retrying in 3s...`);
      setTimeout(connectCdp, 3000);
    });
}

// WebSocket server for frontend clients
const server = http.createServer((req, res) => {
  res.writeHead(200, { "Content-Type": "text/plain" });
  res.end("Screencast relay running\n");
});

const wss = new WebSocket.Server({ server });

wss.on("connection", (ws) => {
  clients.add(ws);
  log(`Client connected (total: ${clients.size})`);

  ws.on("close", () => {
    clients.delete(ws);
    log(`Client disconnected (total: ${clients.size})`);
  });

  ws.on("error", () => {
    clients.delete(ws);
  });
});

server.listen(RELAY_PORT, "0.0.0.0", () => {
  log(`WebSocket relay listening on port ${RELAY_PORT}`);
  connectCdp();
});
