"""3-Tier Adaptive Tunnel Engine: Direct/System VPN -> Modern PAC Proxy -> Zero-407 Browser VPN Binary Relay."""

from __future__ import annotations

import asyncio
import fnmatch
import json
import struct
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator
from urllib.parse import urlparse

import psutil
from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession
from fastapi import WebSocket


def default_curl_options(ipv4_only: bool = False) -> dict[int, int]:
    """Low-latency keep-alive & DNS-cached libcurl socket options."""
    opts: dict[int, int] = {
        int(CurlOpt.DNS_CACHE_TIMEOUT): 300,
        int(CurlOpt.TCP_KEEPALIVE): 1,
        int(CurlOpt.TCP_NODELAY): 1,
        int(CurlOpt.BUFFERSIZE): 524288,
    }
    if ipv4_only:
        opts[int(CurlOpt.IPRESOLVE)] = 1
    return opts


def create_session(ipv4_only: bool = False) -> AsyncSession:
    """Create an HTTP/2+3 impersonating curl_cffi session with tuned TCP/DNS options."""
    return AsyncSession(impersonate="chrome131", curl_options=default_curl_options(ipv4_only=ipv4_only))

from core.database import Database
from core.engine.pac_eval import evaluate_pac
from core.models import ProxySyncPayload, TunnelTier

_VPN_ADAPTER_KEYWORDS = (
    "wireguard",
    "wintun",
    "tun",
    "tap",
    "openvpn",
    "nordlynx",
    "protonvpn",
    "mullvad",
    "tailscale",
    "cloudflare",
    "warp",
    "expressvpn",
    "surfshark",
    "windscribe",
    "cisco anyconnect",
)


def detect_system_vpn_adapter() -> str | None:
    """Detect active OS-level L3 VPN/TUN network interfaces."""
    try:
        stats = psutil.net_if_stats()
        for iface, st in stats.items():
            if not st.isup:
                continue
            low = iface.lower()
            if any(k in low for k in _VPN_ADAPTER_KEYWORDS):
                return iface
    except Exception:
        pass
    return None


@dataclass
class RelayStreamHandle:
    request_id: str
    queue: asyncio.Queue[bytes | None] = field(default_factory=lambda: asyncio.Queue(maxsize=1024))
    status_code: int = 200
    response_headers: dict[str, str] = field(default_factory=dict)
    meta_event: asyncio.Event = field(default_factory=asyncio.Event)
    error: str | None = None
    unacked_bytes: int = 0
    done: bool = False


class BrowserRelayHub:
    """Manages binary WebSocket relay channels with Chrome MV3 Offscreen worker."""

    def __init__(self) -> None:
        self._ws: WebSocket | None = None
        self._send_lock = asyncio.Lock()
        self._streams: dict[str, RelayStreamHandle] = {}
        self._pac_cache: dict[str, str] = {}
        self.last_heartbeat: float = 0.0
        self.extension_version: str = ""
        self.total_relayed_bytes: int = 0

    def _enqueue_sentinel(self, handle: RelayStreamHandle) -> None:
        """Non-blocking sentinel delivery ensuring ws_relay never deadlocks on stalled consumers."""
        try:
            handle.queue.put_nowait(None)
        except asyncio.QueueFull:
            try:
                handle.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                handle.queue.put_nowait(None)
            except asyncio.QueueFull:
                pass

    @property
    def connected(self) -> bool:
        return self._ws is not None and (time.time() - self.last_heartbeat) < 45.0

    async def attach(self, ws: WebSocket) -> None:
        self._ws = ws
        self.last_heartbeat = time.time()

    def detach(self, ws: WebSocket) -> None:
        if self._ws is ws:
            self._ws = None
            for handle in list(self._streams.values()):
                if not handle.done:
                    handle.error = "Browser relay disconnected"
                    handle.done = True
                    handle.meta_event.set()
                    self._enqueue_sentinel(handle)

    async def send_json(self, payload: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            raise RuntimeError("Browser VPN Relay is not connected")
        async with self._send_lock:
            await ws.send_text(json.dumps(payload))

    async def handle_text_message(self, raw: str) -> None:
        msg = json.loads(raw)
        mtype = msg.get("type")
        if mtype == "HELLO":
            self.last_heartbeat = time.time()
            self.extension_version = str(msg.get("version", ""))
        elif mtype == "PING":
            self.last_heartbeat = time.time()
            await self.send_json({"type": "PONG", "ts": time.time()})
        elif mtype == "RELAY_META":
            req_id = msg.get("requestId", "")
            handle = self._streams.get(req_id)
            if handle:
                handle.status_code = int(msg.get("status", 200))
                handle.response_headers = {str(k).lower(): str(v) for k, v in (msg.get("headers") or {}).items()}
                handle.meta_event.set()
        elif mtype == "RELAY_END":
            req_id = msg.get("requestId", "")
            handle = self._streams.get(req_id)
            if handle:
                handle.done = True
                handle.meta_event.set()
                self._enqueue_sentinel(handle)
        elif mtype == "RELAY_ERROR":
            req_id = msg.get("requestId", "")
            handle = self._streams.get(req_id)
            if handle:
                handle.error = str(msg.get("error", "Unknown relay error"))
                handle.done = True
                handle.meta_event.set()
                self._enqueue_sentinel(handle)

    async def handle_binary_frame(self, frame: bytes) -> None:
        """Decode [4B uint32be header_len][UTF-8 JSON header][raw payload]."""
        if len(frame) < 4:
            return
        header_len = struct.unpack(">I", frame[:4])[0]
        if len(frame) < 4 + header_len:
            return
        meta = json.loads(frame[4 : 4 + header_len].decode("utf-8"))
        payload = frame[4 + header_len :]
        req_id = meta.get("requestId", "")
        handle = self._streams.get(req_id)
        if not handle or handle.done:
            return
        self.total_relayed_bytes += len(payload)
        try:
            handle.queue.put_nowait(payload)
        except asyncio.QueueFull:
            handle.error = "Relay consumer queue overflow"
            handle.done = True
            self._enqueue_sentinel(handle)

    async def open_stream(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        start: int | None = None,
        end: int | None = None,
        method: str = "GET",
    ) -> RelayStreamHandle:
        req_id = uuid.uuid4().hex[:16]
        handle = RelayStreamHandle(request_id=req_id)
        self._streams[req_id] = handle
        req_headers = dict(headers or {})
        if start is not None and end is not None:
            req_headers["Range"] = f"bytes={start}-{end}"
        elif start is not None and start > 0:
            req_headers["Range"] = f"bytes={start}-"
        await self.send_json(
            {
                "type": "RELAY_FETCH",
                "requestId": req_id,
                "url": url,
                "method": method,
                "headers": req_headers,
            }
        )
        try:
            await asyncio.wait_for(handle.meta_event.wait(), timeout=25.0)
        except asyncio.TimeoutError:
            await self.close_stream(req_id, abort=True)
            raise RuntimeError("Browser VPN Relay meta handshake timed out")
        if handle.error and handle.status_code >= 400:
            err = handle.error
            await self.close_stream(req_id, abort=False)
            raise RuntimeError(err)
        return handle

    async def iter_stream(self, handle: RelayStreamHandle) -> AsyncIterator[bytes]:
        try:
            while True:
                chunk = await handle.queue.get()
                if chunk is None:
                    if handle.error:
                        raise RuntimeError(handle.error)
                    break
                yield chunk
                handle.unacked_bytes += len(chunk)
                if handle.unacked_bytes >= 262144:
                    ack = handle.unacked_bytes
                    handle.unacked_bytes = 0
                    try:
                        await self.send_json({"type": "RELAY_ACK", "requestId": handle.request_id, "bytesAcked": ack})
                    except Exception:
                        pass
        finally:
            await self.close_stream(handle.request_id, abort=not handle.done)

    async def close_stream(self, request_id: str, abort: bool = False) -> None:
        handle = self._streams.pop(request_id, None)
        if handle and not handle.done:
            handle.done = True
            if abort and self._ws is not None:
                try:
                    await self.send_json({"type": "RELAY_ABORT", "requestId": request_id})
                except Exception:
                    pass

    async def fetch_bytes(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        start: int | None = None,
        end: int | None = None,
        method: str = "GET",
    ) -> tuple[int, dict[str, str], bytes]:
        handle = await self.open_stream(url, headers=headers, start=start, end=end, method=method)
        buf = bytearray()
        async for chunk in self.iter_stream(handle):
            buf.extend(chunk)
        return handle.status_code, handle.response_headers, bytes(buf)


@dataclass
class ProbeResult:
    final_url: str
    status_code: int
    headers: dict[str, str]
    total_bytes: int
    accept_ranges: bool
    tunnel_tier: TunnelTier
    http_protocol: str
    remote_ip: str
    first_chunk: bytes = b""


class AdaptiveTunnelResolver:
    """Cascading 3-tier transport resolver handling OS VPNs, PAC proxies, and browser VPN extensions."""

    def __init__(self, db: Database, relay: BrowserRelayHub) -> None:
        self.db = db
        self.relay = relay
        self.proxy_state = ProxySyncPayload()
        self.system_vpn_iface: str | None = detect_system_vpn_adapter()

    def update_proxy_state(self, payload: ProxySyncPayload) -> None:
        self.proxy_state = payload

    def current_environment_summary(self) -> dict[str, Any]:
        self.system_vpn_iface = detect_system_vpn_adapter()
        mode = self.proxy_state.mode
        vpn_ext = self.proxy_state.vpn_extension_detected or mode in ("pac_script", "fixed_servers", "vpn_extension")
        active_default = TunnelTier.DIRECT
        if self.system_vpn_iface:
            active_default = TunnelTier.SYSTEM_VPN
        elif vpn_ext and self.relay.connected:
            active_default = TunnelTier.BROWSER_VPN_RELAY
        elif vpn_ext:
            active_default = TunnelTier.PROXY_PASSTHROUGH

        return {
            "active_default_tier": active_default.value,
            "system_vpn_iface": self.system_vpn_iface,
            "browser_proxy_mode": mode,
            "vpn_extension_detected": vpn_ext,
            "extension_names": self.proxy_state.extension_names,
            "relay_connected": self.relay.connected,
            "relay_total_bytes": self.relay.total_relayed_bytes,
        }

    def _matches_bypass(self, host: str) -> bool:
        for pat in self.proxy_state.bypass_list:
            if pat == "<local>" and "." not in host:
                return True
            if fnmatch.fnmatch(host.lower(), pat.lower()):
                return True
        return False

    async def resolve_proxy_url(self, target_url: str) -> str | None:
        host = urlparse(target_url).hostname or ""
        if self._matches_bypass(host):
            return None
        mode = self.proxy_state.mode
        if mode == "direct":
            return None
        if mode == "pac_script":
            script = self.proxy_state.pac_data
            if not script and self.proxy_state.pac_url:
                try:
                    async with AsyncSession(impersonate="chrome131") as s:
                        r = await s.get(self.proxy_state.pac_url, timeout=8)
                        if r.status_code == 200:
                            script = r.text
                except Exception:
                    script = None
            if script:
                return await evaluate_pac(script, target_url)
        if mode == "fixed_servers":
            scheme = urlparse(target_url).scheme.lower()
            if self.proxy_state.single_proxy:
                return self.proxy_state.single_proxy
            if scheme == "https" and self.proxy_state.https_proxy:
                return self.proxy_state.https_proxy
            if scheme == "http" and self.proxy_state.http_proxy:
                return self.proxy_state.http_proxy
            if scheme == "ftp" and self.proxy_state.ftp_proxy:
                return self.proxy_state.ftp_proxy
            return self.proxy_state.fallback_proxy
        return None

    async def _probe_once(
        self, url: str, req_headers: dict[str, str], proxy_url: str | None = None, ipv4_only: bool = False
    ) -> tuple[int, dict[str, str], str, str, str, bytes]:
        async with create_session(ipv4_only=ipv4_only) as session:
            resp = await session.get(
                url,
                headers=req_headers,
                proxy=proxy_url,
                stream=True,
                allow_redirects=True,
                timeout=20,
            )
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            http_ver = getattr(resp, "http_version", None)
            proto_str = "HTTP/3" if str(http_ver) in ("3", "30", "HTTP/3") else ("HTTP/2" if str(http_ver) in ("2", "20", "HTTP/2") else "HTTP/1.1")
            remote_ip = getattr(resp, "primary_ip", "") or ""
            buf = bytearray()
            try:
                async for chunk in resp.aiter_content():
                    buf.extend(chunk)
                    if len(buf) >= 2048:
                        break
            finally:
                quit_ev = getattr(resp, "quit_now", None)
                if quit_ev is not None:
                    quit_ev.set()
                try:
                    await asyncio.wait_for(resp.aclose(), timeout=2.0)
                except Exception:
                    stream_task = getattr(resp, "astream_task", None)
                    if stream_task is not None and not stream_task.done():
                        stream_task.cancel()
            return resp.status_code, hdrs, str(resp.url), proto_str, str(remote_ip), bytes(buf[:2048])

    async def _probe_curl(
        self, url: str, headers: dict[str, str], proxy_url: str | None = None
    ) -> tuple[int, dict[str, str], str, str, str, bytes]:
        req_headers = dict(headers)
        added_range = "Range" not in req_headers and "range" not in req_headers
        if added_range:
            req_headers["Range"] = "bytes=0-1023"
        try:
            res = await self._probe_once(url, req_headers, proxy_url=proxy_url, ipv4_only=False)
        except Exception as exc:
            if "timed out" in str(exc).lower() or "(28)" in str(exc):
                res = await self._probe_once(url, req_headers, proxy_url=proxy_url, ipv4_only=True)
            else:
                raise
        # Authenticated or signed-PDF endpoints sometimes return 400/403/405/416 when Range header is present:
        # retry once with plain GET (no Range) before declaring failure.
        if res[0] in (400, 403, 405, 416) and any(k.lower() == "range" for k in req_headers):
            plain_hdrs = {k: v for k, v in req_headers.items() if k.lower() != "range"}
            try:
                res2 = await self._probe_once(url, plain_hdrs, proxy_url=proxy_url, ipv4_only=False)
            except Exception:
                res2 = await self._probe_once(url, plain_hdrs, proxy_url=proxy_url, ipv4_only=True)
            if res2[0] < 400 or res[0] == 416:
                return res2
        return res

    async def _relay_probe(self, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        status, hdrs, data = await self.relay.fetch_bytes(url, headers=headers, start=0, end=1023)
        if status in (400, 403, 405, 416):
            handle = await self.relay.open_stream(url, headers=headers)
            buf = bytearray()
            try:
                async for chunk in self.relay.iter_stream(handle):
                    buf.extend(chunk)
                    if len(buf) >= 2048:
                        break
            finally:
                await self.relay.close_stream(handle.request_id, abort=True)
            return handle.status_code, handle.response_headers, bytes(buf[:2048])
        return status, hdrs, data[:2048]

    def _parse_probe(
        self,
        status: int,
        hdrs: dict[str, str],
        final_url: str,
        tier: TunnelTier,
        proto: str,
        remote_ip: str,
        first_chunk: bytes,
    ) -> ProbeResult:
        accept_ranges = hdrs.get("accept-ranges", "").lower() == "bytes" or status == 206
        total_bytes = 0
        if "content-range" in hdrs:
            cr = hdrs["content-range"]
            if "/" in cr:
                tail = cr.split("/")[-1].strip()
                if tail.isdigit():
                    total_bytes = int(tail)
                    accept_ranges = True
        if total_bytes == 0 and "content-length" in hdrs and status == 200:
            cl = hdrs["content-length"].strip()
            if cl.isdigit():
                total_bytes = int(cl)
        return ProbeResult(
            final_url=final_url,
            status_code=status,
            headers=hdrs,
            total_bytes=total_bytes,
            accept_ranges=accept_ranges,
            tunnel_tier=tier,
            http_protocol=proto,
            remote_ip=remote_ip,
            first_chunk=first_chunk,
        )

    async def probe(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        preferred_tier: TunnelTier | None = None,
    ) -> ProbeResult:
        req_headers = dict(headers or {})
        domain = (urlparse(url).hostname or "").lower()

        # Consult Domain Transport Memory unless caller explicitly pins a tier
        if preferred_tier is None and domain:
            prof = self.db.get_domain_profile(domain)
            if prof and prof.get("preferred_tier") == TunnelTier.BROWSER_VPN_RELAY.value and self.relay.connected:
                preferred_tier = TunnelTier.BROWSER_VPN_RELAY

        # Explicit Browser Relay request
        if preferred_tier == TunnelTier.BROWSER_VPN_RELAY and self.relay.connected:
            status, hdrs, data = await self._relay_probe(url, req_headers)
            return self._parse_probe(status, hdrs, url, TunnelTier.BROWSER_VPN_RELAY, "Browser Fetch", "Browser VPN", data[:2048])

        # Check if browser has an active proxy / VPN extension
        proxy_url = await self.resolve_proxy_url(url)
        vpn_ext_active = self.proxy_state.vpn_extension_detected or self.proxy_state.mode in (
            "pac_script",
            "fixed_servers",
            "vpn_extension",
        )

        # Tier 2: Direct proxy passthrough if proxy URL resolves cleanly
        if proxy_url:
            try:
                status, hdrs, final_url, proto, rip, chunk = await self._probe_curl(url, req_headers, proxy_url=proxy_url)
                if status in (200, 206):
                    if domain:
                        self.db.upsert_domain_profile(domain, TunnelTier.PROXY_PASSTHROUGH.value)
                    return self._parse_probe(status, hdrs, final_url, TunnelTier.PROXY_PASSTHROUGH, proto, rip, chunk)
                # 407 Proxy Auth Required or 403 IP/Session mismatch -> upgrade to Tier 3 Browser Relay
                if status in (407, 403, 401) and self.relay.connected:
                    r_status, r_hdrs, r_data = await self._relay_probe(url, req_headers)
                    if r_status < 400:
                        if domain:
                            self.db.upsert_domain_profile(domain, TunnelTier.BROWSER_VPN_RELAY.value)
                        return self._parse_probe(r_status, r_hdrs, url, TunnelTier.BROWSER_VPN_RELAY, "Browser Fetch", "Browser VPN", r_data[:2048])
            except Exception:
                if self.relay.connected:
                    r_status, r_hdrs, r_data = await self._relay_probe(url, req_headers)
                    if domain:
                        self.db.upsert_domain_profile(domain, TunnelTier.BROWSER_VPN_RELAY.value)
                    return self._parse_probe(r_status, r_hdrs, url, TunnelTier.BROWSER_VPN_RELAY, "Browser Fetch", "Browser VPN", r_data[:2048])

        # If a browser VPN extension is active but opaque (no accessible proxy creds) and relay is connected -> Tier 3
        if vpn_ext_active and not proxy_url and self.relay.connected:
            try:
                r_status, r_hdrs, r_data = await self._relay_probe(url, req_headers)
                if r_status < 400:
                    if domain:
                        self.db.upsert_domain_profile(domain, TunnelTier.BROWSER_VPN_RELAY.value)
                    return self._parse_probe(r_status, r_hdrs, url, TunnelTier.BROWSER_VPN_RELAY, "Browser Fetch", "Browser VPN", r_data[:2048])
            except Exception:
                pass

        # Tier 1: Direct / OS System VPN via curl_cffi BoringSSL Chrome TLS impersonation
        tier1 = TunnelTier.SYSTEM_VPN if self.system_vpn_iface else TunnelTier.DIRECT
        try:
            status, hdrs, final_url, proto, rip, chunk = await self._probe_curl(url, req_headers, proxy_url=None)
            if status in (401, 403, 429) and self.relay.connected:
                # Fallback to Browser VPN Relay if CDN locks TLS/cookies/IP to browser
                r_status, r_hdrs, r_data = await self._relay_probe(url, req_headers)
                if r_status < 400:
                    if domain:
                        self.db.upsert_domain_profile(domain, TunnelTier.BROWSER_VPN_RELAY.value)
                    return self._parse_probe(r_status, r_hdrs, url, TunnelTier.BROWSER_VPN_RELAY, "Browser Fetch", "Browser VPN", r_data[:2048])
            if status < 400 and domain:
                self.db.upsert_domain_profile(domain, tier1.value)
            return self._parse_probe(status, hdrs, final_url, tier1, proto, rip, chunk)
        except Exception as exc:
            if self.relay.connected:
                r_status, r_hdrs, r_data = await self._relay_probe(url, req_headers)
                if domain:
                    self.db.upsert_domain_profile(domain, TunnelTier.BROWSER_VPN_RELAY.value)
                return self._parse_probe(r_status, r_hdrs, url, TunnelTier.BROWSER_VPN_RELAY, "Browser Fetch", "Browser VPN", r_data[:2048])
            raise RuntimeError(f"All transport tiers failed for {url}: {exc}") from exc

    async def fetch_range_bytes(
        self,
        url: str,
        start: int,
        end: int,
        headers: dict[str, str] | None = None,
        tier: TunnelTier | None = None,
    ) -> bytes:
        """Fetch an exact [start, end] inclusive byte range through the selected tunnel tier."""
        req_headers = dict(headers or {})
        if tier == TunnelTier.BROWSER_VPN_RELAY:
            status, _, data = await self.relay.fetch_bytes(url, headers=req_headers, start=start, end=end)
            if status >= 400:
                raise RuntimeError(f"Relay range fetch failed with HTTP {status}")
            return data

        proxy_url = await self.resolve_proxy_url(url) if tier == TunnelTier.PROXY_PASSTHROUGH else None
        req_headers["Range"] = f"bytes={start}-{end}"
        async with create_session() as session:
            resp = await session.get(url, headers=req_headers, proxy=proxy_url, allow_redirects=True, timeout=30)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code} fetching range {start}-{end}")
            return resp.content

    async def fetch_full_bytes(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        tier: TunnelTier | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        if tier == TunnelTier.BROWSER_VPN_RELAY:
            return await self.relay.fetch_bytes(url, headers=headers)
        proxy_url = await self.resolve_proxy_url(url) if tier == TunnelTier.PROXY_PASSTHROUGH else None
        async with create_session() as session:
            resp = await session.get(url, headers=headers or {}, proxy=proxy_url, allow_redirects=True, timeout=30)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code} fetching {url}")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status_code, hdrs, resp.content
