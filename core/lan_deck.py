"""Pure-Python ISO/IEC 18004 QR Code SVG Generator (Byte Mode, ECC Level M) + LAN Mobile Deck."""

from __future__ import annotations

import json
import socket

# GF(256) with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(deg: int) -> list[int]:
    poly = [1]
    for i in range(deg):
        nxt = [0] * (len(poly) + 1)
        g = _GF_EXP[i]
        for j, p in enumerate(poly):
            nxt[j] ^= p
            nxt[j + 1] ^= _gf_mul(p, g)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ecc_len: int) -> list[int]:
    gen = _rs_gen_poly(ecc_len)
    res = data + [0] * ecc_len
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data) :]


# Version -> (size, data_codewords_M, ecc_per_block_M, num_blocks_g1, data_per_g1, num_blocks_g2, data_per_g2, align_pos)
_QR_VER_M: dict[int, tuple[int, int, int, int, int, int, int, tuple[int, ...]]] = {
    1: (21, 16, 10, 1, 16, 0, 0, ()),
    2: (25, 28, 16, 1, 28, 0, 0, (6, 18)),
    3: (29, 44, 26, 1, 44, 0, 0, (6, 22)),
    4: (33, 64, 18, 2, 32, 0, 0, (6, 26)),
    5: (37, 86, 24, 2, 43, 0, 0, (6, 30)),
    6: (41, 108, 16, 4, 27, 0, 0, (6, 34)),
    7: (45, 124, 18, 4, 31, 0, 0, (6, 22, 38)),
    8: (49, 154, 22, 2, 38, 2, 39, (6, 24, 42)),
}


def _select_version(byte_len: int) -> int:
    for v in sorted(_QR_VER_M):
        cap = _QR_VER_M[v][1]
        # 4 bits mode + 8 bits length (ver 1..9) + data bytes + 4 bits terminator -> ceil
        needed_bytes = 2 + byte_len
        if needed_bytes <= cap:
            return v
    raise ValueError("Payload exceeds Version 8 Byte Mode ECC-M capacity")


def encode_qr_matrix(text: str) -> list[list[int]]:
    payload = text.encode("utf-8")
    ver = _select_version(len(payload))
    size, total_data_cw, ecc_per_block, b1, d1, b2, d2, align = _QR_VER_M[ver]

    # Build bit stream (Mode 0100 = Byte, char count 8 bits)
    bits: list[int] = [0, 1, 0, 0]
    for bit_pos in range(7, -1, -1):
        bits.append((len(payload) >> bit_pos) & 1)
    for byte in payload:
        for bit_pos in range(7, -1, -1):
            bits.append((byte >> bit_pos) & 1)
    # Terminator + pad to byte boundary
    max_bits = total_data_cw * 8
    bits.extend([0] * min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    pad_bytes = [0xEC, 0x11]
    pad_idx = 0
    while len(bits) < max_bits:
        pb = pad_bytes[pad_idx % 2]
        pad_idx += 1
        for bit_pos in range(7, -1, -1):
            bits.append((pb >> bit_pos) & 1)

    data_cw = [sum(bits[i + b] << (7 - b) for b in range(8)) for i in range(0, len(bits), 8)]

    # Split into blocks and interleave
    data_blocks: list[list[int]] = []
    ecc_blocks: list[list[int]] = []
    pos = 0
    for _ in range(b1):
        blk = data_cw[pos : pos + d1]
        pos += d1
        data_blocks.append(blk)
        ecc_blocks.append(_rs_encode(blk, ecc_per_block))
    for _ in range(b2):
        blk = data_cw[pos : pos + d2]
        pos += d2
        data_blocks.append(blk)
        ecc_blocks.append(_rs_encode(blk, ecc_per_block))

    interleaved: list[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for blk in data_blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ecc_per_block):
        for eb in ecc_blocks:
            interleaved.append(eb[i])

    out_bits: list[int] = []
    for cw in interleaved:
        for bp in range(7, -1, -1):
            out_bits.append((cw >> bp) & 1)
    out_bits.extend([0] * 7)  # remainder bits for ver 2-6

    grid = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = True

    def _draw_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    _set_func(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    _set_func(r, c, 1)
                else:
                    _set_func(r, c, 0)

    _draw_finder(0, 0)
    _draw_finder(0, size - 7)
    _draw_finder(size - 7, 0)

    # Alignment patterns
    for r_c in align:
        for c_c in align:
            if reserved[r_c][c_c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
                    _set_func(r_c + dr, c_c + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        _set_func(6, i, 1 - (i % 2))
        _set_func(i, 6, 1 - (i % 2))

    # Dark module & format placeholder
    _set_func(size - 8, 8, 1)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        if i < 7:
            reserved[size - 1 - i][8] = True

    # Version >= 7 requires 18-bit BCH Version Information (generator 0x1F25) in two 6x3 blocks
    if ver >= 7:
        v_rem = ver << 12
        for bp in range(17, 11, -1):
            if (v_rem >> bp) & 1:
                v_rem ^= 0x1F25 << (bp - 12)
        ver_bits = (ver << 12) | v_rem
        for bit_idx in range(18):
            bit_val = (ver_bits >> bit_idx) & 1
            r_block = bit_idx // 3
            c_block = (size - 11) + (bit_idx % 3)
            _set_func(r_block, c_block, bit_val)
            _set_func(c_block, r_block, bit_val)

    # Place data bits in zig-zag
    b_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    grid[r][c] = out_bits[b_idx] if b_idx < len(out_bits) else 0
                    b_idx += 1
        upward = not upward
        col -= 2

    # Apply mask pattern 0 ((r + c) % 2 == 0) -> reliable & crisp, evaluate best of 8 masks
    def _apply_mask(mask_id: int) -> list[list[int]]:
        m = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if reserved[r][c]:
                    continue
                cond = (
                    (r + c) % 2 == 0 if mask_id == 0 else
                    r % 2 == 0 if mask_id == 1 else
                    c % 3 == 0 if mask_id == 2 else
                    (r + c) % 3 == 0 if mask_id == 3 else
                    ((r // 2) + (c // 3)) % 2 == 0 if mask_id == 4 else
                    ((r * c) % 2 + (r * c) % 3) == 0 if mask_id == 5 else
                    (((r * c) % 2 + (r * c) % 3) % 2) == 0 if mask_id == 6 else
                    (((r + c) % 2 + (r * c) % 3) % 2) == 0
                )
                if cond:
                    m[r][c] ^= 1
        # Format bits: ECC Level M = 00 -> (00 << 3) | mask_id
        fmt_data = (0 << 3) | mask_id
        rem = fmt_data << 10
        for bp in range(14, 9, -1):
            if (rem >> bp) & 1:
                rem ^= 0x537 << (bp - 10)
        fmt_val = ((fmt_data << 10) | rem) ^ 0x5412
        for i in range(6):
            bit = (fmt_val >> i) & 1
            m[8][size - 1 - i] = bit if i < 6 else m[8][size - 1 - i]
        # Exact standard format coordinates
        coords_a = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
        coords_b = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8), (size - 6, 8), (size - 7, 8), (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
        for idx, (rr, cc) in enumerate(coords_a):
            bit = (fmt_val >> (14 - idx)) & 1
            m[rr][cc] = bit
        for idx, (rr, cc) in enumerate(coords_b):
            bit = (fmt_val >> (14 - idx)) & 1
            m[rr][cc] = bit
        return m

    def _penalty(m: list[list[int]]) -> int:
        score = 0
        for r in range(size):
            run = 1
            for c in range(1, size):
                if m[r][c] == m[r][c - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if m[r][c] == m[r - 1][c]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        return score

    best_mat = min((_apply_mask(mid) for mid in range(8)), key=_penalty)
    return best_mat


def render_qr_svg(text: str, module_px: int = 6, fg: str = "#141517", bg: str = "#FFFFFF") -> str:
    mat = encode_qr_matrix(text)
    quiet = 3
    dim = (len(mat) + quiet * 2) * module_px
    rects = []
    for r, row in enumerate(mat):
        for c, val in enumerate(row):
            if val:
                x = (c + quiet) * module_px
                y = (r + quiet) * module_px
                rects.append(f'<rect x="{x}" y="{y}" width="{module_px}" height="{module_px}" fill="{fg}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="{dim}" height="{dim}" fill="{bg}"/>'
        + "".join(rects)
        + "</svg>"
    )


def detect_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def build_mobile_deck_html(token: str) -> str:
    js_tok = json.dumps(token).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1" />
<title>Kestrel LAN Mobile Deck</title>
<style>
  :root {{ --bg:#0E0F11; --panel:#15171A; --line:rgba(255,255,255,0.09); --ink:#ECEEF0; --sub:#8B929E; --acc:#E85520; --ok:#22C55E; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--ink); padding:16px; }}
  .hdr {{ display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid var(--line); padding-bottom:12px; margin-bottom:16px; }}
  .brand {{ font-weight:700; letter-spacing:-0.02em; font-size:18px; }}
  .pill {{ font-family:monospace; font-size:12px; padding:4px 8px; border:1px solid var(--line); border-radius:4px; color:var(--ok); }}
  .box {{ background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:14px; margin-bottom:16px; }}
  input {{ width:100%; background:#0E0F11; border:1px solid var(--line); color:var(--ink); padding:12px; border-radius:6px; font-size:15px; margin-bottom:10px; }}
  button {{ width:100%; background:var(--acc); color:#fff; border:none; padding:12px; border-radius:6px; font-weight:600; font-size:15px; cursor:pointer; }}
  .row {{ padding:10px 0; border-bottom:1px solid var(--line); display:flex; justify-content:space-between; align-items:center; gap:8px; }}
  .row:last-child {{ border-bottom:none; }}
  .name {{ font-size:13px; word-break:break-all; }}
  .meta {{ font-family:monospace; font-size:11px; color:var(--sub); margin-top:4px; }}
  a.dl {{ color:var(--acc); font-family:monospace; font-size:12px; text-decoration:none; border:1px solid var(--acc); padding:5px 8px; border-radius:4px; white-space:nowrap; }}
</style>
</head>
<body>
  <div class="hdr">
    <div class="brand">KESTREL // MOBILE DECK</div>
    <div class="pill" id="speed">0 B/s</div>
  </div>
  <div class="box">
    <input id="url" type="url" placeholder="Paste X, TikTok, YouTube, Magnet, or direct URL..." />
    <button onclick="sendUrl()">Push to PC Queue</button>
    <div id="msg" class="meta"></div>
  </div>
  <div class="box">
    <div class="meta" style="margin-bottom:8px;">RECENT & ACTIVE TRANSFERS</div>
    <div id="list">Loading...</div>
  </div>
<script>
const TOKEN = {js_tok};
async function sendUrl() {{
  const u = document.getElementById('url').value.trim();
  if (!u) return;
  const r = await fetch('/api/mobile/push?token=' + encodeURIComponent(TOKEN), {{
    method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify({{url: u}})
  }});
  const d = await r.json();
  document.getElementById('msg').textContent = r.ok ? ('Queued: ' + (d.filename || d.status)) : (d.detail || 'Error');
  if (r.ok) document.getElementById('url').value = '';
  refresh();
}}
function esc(s) {{
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}}
function fmtBytes(b) {{
  if (!b) return '0 B';
  const u = ['B','KB','MB','GB']; let i = 0;
  while (b >= 1024 && i < u.length - 1) {{ b /= 1024; i++; }}
  return b.toFixed(1) + ' ' + u[i];
}}
async function refresh() {{
  const r = await fetch('/api/mobile/state?token=' + encodeURIComponent(TOKEN));
  if (!r.ok) return;
  const d = await r.json();
  document.getElementById('speed').textContent = fmtBytes(d.total_speed_bps) + '/s';
  const el = document.getElementById('list');
  el.innerHTML = d.downloads.slice(0, 20).map(item => `
    <div class="row">
      <div>
        <div class="name">${{esc(item.filename)}}</div>
        <div class="meta">${{esc(String(item.status).toUpperCase())}} · ${{Number(item.progress).toFixed(1)}}% · ${{fmtBytes(item.downloaded_bytes)}}</div>
      </div>
      ${{item.status === 'completed' ? `<a class="dl" href="/api/mobile/pull/${{encodeURIComponent(item.id)}}?token=${{encodeURIComponent(TOKEN)}}">PULL</a>` : ''}}
    </div>`).join('') || '<div class="meta">No transfers yet</div>';
}}
refresh();
setInterval(refresh, 1500);
</script>
</body>
</html>"""
