/**
 * MV3 Offscreen Worker: Zero-407 Browser VPN Binary WebSocket Relay.
 * Connects to ws://127.0.0.1:17920/ws/relay and streams parallel authenticated fetch()
 * responses (routed through any active browser VPN extension) in binary frames with credit backpressure.
 */

const WS_URL = "ws://127.0.0.1:17920/ws/relay";
const MAX_IN_FLIGHT = 4 * 1024 * 1024; // 4 MB flow-control ceiling per stream

interface ActiveStream {
  controller: AbortController;
  inFlightBytes: number;
  resumeWaiter: (() => void) | null;
}

const activeStreams = new Map<string, ActiveStream>();
let ws: WebSocket | null = null;
let reconnectTimer: number | null = null;

function packBinaryFrame(meta: { requestId: string; offset: number }, payload: Uint8Array): ArrayBuffer {
  const headerBytes = new TextEncoder().encode(JSON.stringify(meta));
  const out = new Uint8Array(4 + headerBytes.length + payload.byteLength);
  const dv = new DataView(out.buffer);
  dv.setUint32(0, headerBytes.length, false); // big-endian
  out.set(headerBytes, 4);
  out.set(payload, 4 + headerBytes.length);
  return out.buffer;
}

function sendJson(obj: Record<string, unknown>) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
  }
}

async function handleRelayFetch(msg: { requestId: string; url: string; method?: string; headers?: Record<string, string> }) {
  const { requestId, url, method = "GET", headers = {} } = msg;
  const controller = new AbortController();
  const state: ActiveStream = { controller, inFlightBytes: 0, resumeWaiter: null };
  activeStreams.set(requestId, state);

  try {
    // Strip forbidden browser fetch headers safely while preserving Range, Authorization, Accept, etc.
    const cleanHeaders = new Headers();
    for (const [k, v] of Object.entries(headers)) {
      const kl = k.toLowerCase();
      if (kl === "cookie" || kl === "referer" || kl === "user-agent" || kl === "host" || kl === "content-length") continue;
      cleanHeaders.set(k, v);
    }

    const resp = await fetch(url, {
      method,
      headers: cleanHeaders,
      credentials: "include",
      signal: controller.signal,
    });

    const respHeaders: Record<string, string> = {};
    resp.headers.forEach((v, k) => {
      respHeaders[k.toLowerCase()] = v;
    });

    sendJson({
      type: "RELAY_META",
      requestId,
      status: resp.status,
      headers: respHeaders,
    });

    if (!resp.body) {
      const buf = new Uint8Array(await resp.arrayBuffer());
      if (buf.byteLength > 0 && ws && ws.readyState === WebSocket.OPEN) {
        ws.send(packBinaryFrame({ requestId, offset: 0 }, buf));
      }
      sendJson({ type: "RELAY_END", requestId });
      return;
    }

    const reader = resp.body.getReader();
    let offset = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;

      if (state.inFlightBytes >= MAX_IN_FLIGHT) {
        await new Promise<void>((resolve) => {
          state.resumeWaiter = resolve;
        });
      }

      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(packBinaryFrame({ requestId, offset }, value));
        offset += value.byteLength;
        state.inFlightBytes += value.byteLength;
      } else {
        controller.abort();
        break;
      }
    }
    sendJson({ type: "RELAY_END", requestId });
  } catch (err) {
    if (!controller.signal.aborted) {
      sendJson({
        type: "RELAY_ERROR",
        requestId,
        error: err instanceof Error ? err.message : String(err),
      });
    }
  } finally {
    activeStreams.delete(requestId);
  }
}

function connectRelay() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  try {
    ws = new WebSocket(WS_URL);
    ws.binaryType = "arraybuffer";
  } catch {
    scheduleReconnect();
    return;
  }

  ws.onopen = () => {
    sendJson({ type: "HELLO", version: "1.0.0" });
  };

  ws.onmessage = (ev) => {
    if (typeof ev.data !== "string") return;
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "RELAY_FETCH") {
        handleRelayFetch(msg);
      } else if (msg.type === "RELAY_ABORT") {
        const st = activeStreams.get(msg.requestId);
        if (st) {
          st.controller.abort();
          if (st.resumeWaiter) st.resumeWaiter();
          activeStreams.delete(msg.requestId);
        }
      } else if (msg.type === "RELAY_ACK") {
        const st = activeStreams.get(msg.requestId);
        if (st) {
          st.inFlightBytes = Math.max(0, st.inFlightBytes - Number(msg.bytesAcked || 0));
          if (st.inFlightBytes < MAX_IN_FLIGHT && st.resumeWaiter) {
            const r = st.resumeWaiter;
            st.resumeWaiter = null;
            r();
          }
        }
      }
    } catch {
      // ignore
    }
  };

  ws.onclose = () => {
    for (const [, st] of activeStreams) {
      st.controller.abort();
      if (st.resumeWaiter) st.resumeWaiter();
    }
    activeStreams.clear();
    scheduleReconnect();
  };

  ws.onerror = () => {
    ws?.close();
  };
}

function scheduleReconnect() {
  if (reconnectTimer !== null) return;
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = null;
    connectRelay();
  }, 3000);
}

window.setInterval(() => {
  sendJson({ type: "PING", ts: Date.now() });
}, 15000);

connectRelay();
