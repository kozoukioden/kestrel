"""Arbitrary-size modern ES6+ PAC script evaluator powered by Node.js V8."""

from __future__ import annotations

import asyncio
import json
import subprocess
from urllib.parse import urlparse

from core.config import NODE_BIN

_NODE_PAC_RUNNER = r"""
const fs = require('fs');
const vm = require('vm');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const { pacScript, url, host } = input;

function ipToLong(ip) {
  const parts = String(ip).split('.');
  if (parts.length !== 4) return 0;
  return (((+parts[0] << 24) >>> 0) + ((+parts[1] << 16) >>> 0) + ((+parts[2] << 8) >>> 0) + (+parts[3] >>> 0)) >>> 0;
}

const sandbox = {
  isPlainHostName: (h) => !String(h).includes('.'),
  dnsDomainIs: (h, d) => String(h).toLowerCase().endsWith(String(d).toLowerCase()),
  localHostOrDomainIs: (h, hd) => h === hd || h === hd.split('.')[0],
  isResolvable: (h) => true,
  isInNet: (ip, pattern, mask) => {
    const a = ipToLong(ip), p = ipToLong(pattern), m = ipToLong(mask);
    return (a & m) === (p & m);
  },
  dnsResolve: (h) => {
    if (/^\d+\.\d+\.\d+\.\d+$/.test(h)) return h;
    return '127.0.0.1';
  },
  convert_addr: ipToLong,
  myIpAddress: () => '127.0.0.1',
  dnsDomainLevels: (h) => (String(h).match(/\./g) || []).length,
  shExpMatch: (str, shexp) => {
    const esc = String(shexp).replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.');
    return new RegExp('^' + esc + '$', 'i').test(String(str));
  },
  weekdayRange: () => true,
  dateRange: () => true,
  timeRange: () => true,
  alert: () => {},
};

const ctx = vm.createContext(sandbox);
vm.runInContext(pacScript, ctx, { timeout: 1500 });
const res = vm.runInContext(`FindProxyForURL(${JSON.stringify(url)}, ${JSON.stringify(host)})`, ctx, { timeout: 1000 });
process.stdout.write(String(res || 'DIRECT'));
"""


def _parse_pac_result(raw: str) -> str | None:
    """Convert PAC string ('PROXY h:p; DIRECT') to libcurl proxy URL or None for DIRECT."""
    for directive in raw.split(";"):
        part = directive.strip()
        if not part:
            continue
        upper = part.upper()
        if upper.startswith("DIRECT"):
            return None
        tokens = part.split()
        if len(tokens) < 2:
            continue
        kind, addr = tokens[0].upper(), tokens[1]
        if kind == "PROXY":
            return f"http://{addr}"
        if kind == "HTTPS":
            return f"https://{addr}"
        if kind in ("SOCKS5", "SOCKS"):
            return f"socks5h://{addr}"
        if kind == "SOCKS4":
            return f"socks4a://{addr}"
    return None


def evaluate_pac_sync(pac_script: str, target_url: str) -> str | None:
    if not pac_script or not NODE_BIN:
        return None
    host = urlparse(target_url).hostname or ""
    payload = json.dumps({"pacScript": pac_script, "url": target_url, "host": host})
    proc = subprocess.run(
        [NODE_BIN, "-e", _NODE_PAC_RUNNER],
        input=payload,
        text=True,
        capture_output=True,
        timeout=5,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        return None
    return _parse_pac_result(proc.stdout.strip())


async def evaluate_pac(pac_script: str, target_url: str) -> str | None:
    return await asyncio.to_thread(evaluate_pac_sync, pac_script, target_url)
