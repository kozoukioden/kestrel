"""Playwright Chromium DOM Test: verifies 4-Layer Pinpoint Video Attribution on multi-video X/Twitter feed AND multi-video unknown MSE blob pages."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

EXT_DIST = Path(__file__).resolve().parent.parent / "extension" / "dist"


def test_pinpoint_attribution_multi_video_twitter_and_unknown_mse() -> None:
    page_hook_js = (EXT_DIST / "page_hook.js").read_text(encoding="utf-8")
    overlay_js = (EXT_DIST / "content_overlay.js").read_text(encoding="utf-8")

    # Build 4 distinct mock tweet entries in GraphQL JSON + 4 distinct video chunks
    graphql_json = """{
      "data": {
        "home": {
          "timeline_urt": {
            "instructions": [{
              "entries": [
                {"content":{"itemContent":{"tweet_results":{"result":{
                  "rest_id": "100000000001",
                  "core":{"user_results":{"result":{"legacy":{"screen_name":"alice_dev"}}}},
                  "legacy":{"full_text":"Video one test","extended_entities":{"media":[{
                    "id_str":"11111111",
                    "media_url_https":"https://pbs.twimg.com/ext_tw_video_thumb/11111111/pu/img/a1.jpg",
                    "video_info":{"duration_millis":12000,"variants":[
                      {"bitrate":2176000,"content_type":"video/mp4","url":"https://video.twimg.com/ext_tw_video/11111111/pu/vid/1280x720/video_ONE.mp4"},
                      {"bitrate":832000,"content_type":"video/mp4","url":"https://video.twimg.com/ext_tw_video/11111111/pu/vid/640x360/video_ONE_sd.mp4"}
                    ]}
                  }]}}
                }}}}},
                {"content":{"itemContent":{"tweet_results":{"result":{
                  "rest_id": "200000000002",
                  "core":{"user_results":{"result":{"legacy":{"screen_name":"bob_ops"}}}},
                  "legacy":{"full_text":"Video two test","extended_entities":{"media":[{
                    "id_str":"22222222",
                    "media_url_https":"https://pbs.twimg.com/ext_tw_video_thumb/22222222/pu/img/b2.jpg",
                    "video_info":{"duration_millis":18000,"variants":[
                      {"bitrate":2176000,"content_type":"video/mp4","url":"https://video.twimg.com/ext_tw_video/22222222/pu/vid/1280x720/video_TWO.mp4"}
                    ]}
                  }]}}
                }}}}},
                {"content":{"itemContent":{"tweet_results":{"result":{
                  "rest_id": "300000000003",
                  "core":{"user_results":{"result":{"legacy":{"screen_name":"kestrel_target"}}}},
                  "legacy":{"full_text":"TARGET VIDEO THREE","extended_entities":{"media":[{
                    "id_str":"33333333",
                    "media_url_https":"https://pbs.twimg.com/ext_tw_video_thumb/33333333/pu/img/c3.jpg",
                    "video_info":{"duration_millis":45000,"variants":[
                      {"bitrate":4320000,"content_type":"video/mp4","url":"https://video.twimg.com/ext_tw_video/33333333/pu/vid/1920x1080/video_THREE_TARGET.mp4"},
                      {"bitrate":832000,"content_type":"video/mp4","url":"https://video.twimg.com/ext_tw_video/33333333/pu/vid/640x360/video_THREE_sd.mp4"}
                    ]}
                  }]}}
                }}}}},
                {"content":{"itemContent":{"tweet_results":{"result":{
                  "rest_id": "400000000004",
                  "core":{"user_results":{"result":{"legacy":{"screen_name":"dana_media"}}}},
                  "legacy":{"full_text":"Video four test","extended_entities":{"media":[{
                    "id_str":"44444444",
                    "media_url_https":"https://pbs.twimg.com/ext_tw_video_thumb/44444444/pu/img/d4.jpg",
                    "video_info":{"duration_millis":9000,"variants":[
                      {"bitrate":2176000,"content_type":"video/mp4","url":"https://video.twimg.com/ext_tw_video/44444444/pu/vid/1280x720/video_FOUR.mp4"}
                    ]}
                  }]}}
                }}}}}
              ]
            }]
          }
        }
      }
    }"""

    html_twitter = """<!doctype html>
    <html><body style="margin:0;padding:20px;background:#000;color:#fff;">
      <article data-testid="tweet">
        <a href="/alice_dev/status/100000000001">link</a>
        <video id="v1" width="400" height="240" poster="https://pbs.twimg.com/ext_tw_video_thumb/11111111/pu/img/a1.jpg" src="blob:https://x.com/uuid-111"></video>
      </article>
      <article data-testid="tweet">
        <a href="/bob_ops/status/200000000002">link</a>
        <video id="v2" width="400" height="240" poster="https://pbs.twimg.com/ext_tw_video_thumb/22222222/pu/img/b2.jpg" src="blob:https://x.com/uuid-222"></video>
      </article>
      <article data-testid="tweet">
        <a href="/kestrel_target/status/300000000003">link</a>
        <video id="v3" width="400" height="240" poster="https://pbs.twimg.com/ext_tw_video_thumb/33333333/pu/img/c3.jpg" src="blob:https://x.com/uuid-333"></video>
      </article>
      <article data-testid="tweet">
        <a href="/dana_media/status/400000000004">link</a>
        <video id="v4" width="400" height="240" poster="https://pbs.twimg.com/ext_tw_video_thumb/44444444/pu/img/d4.jpg" src="blob:https://x.com/uuid-444"></video>
      </article>
      <script>
        fetch('/i/api/graphql/HomeTimeline').then(r => r.json());
      </script>
    </body></html>"""

    # Unknown site with 3 simultaneous blob: <video> elements bound via real native MSE 64-byte micro-hash
    seg1 = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01webm" + b"ALPHA_STREAM_01_" * 16
    seg2 = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01webm" + b"BETA_TARGET_02__" * 16
    seg3 = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01webm" + b"GAMMA_STREAM_03_" * 16

    html_mse = """<!doctype html>
    <html><body style="margin:0;padding:20px;">
      <video id="m1" width="320" height="180"></video>
      <video id="m2" width="320" height="180"></video>
      <video id="m3" width="320" height="180"></video>
      <script>
        async function wireStream(vidId, segUrl) {
          const v = document.getElementById(vidId);
          const ms = new MediaSource();
          const url = URL.createObjectURL(ms);
          v.src = url;
          await new Promise(res => ms.addEventListener('sourceopen', res, { once: true }));
          const sb = ms.addSourceBuffer('video/webm; codecs="vp8"');
          const ab = await (await fetch(segUrl)).arrayBuffer();
          try { sb.appendBuffer(ab); } catch (e) {}
        }
        window.addEventListener('load', () => {
          wireStream('m1', '/cdn/alpha_stream_1.m4s');
          wireStream('m2', '/cdn/beta_target_2.m4s');
          wireStream('m3', '/cdn/gamma_stream_3.m4s');
        });
      </script>
    </body></html>"""

    class MockSiteHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/twitter":
                b = html_twitter.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif self.path.startswith("/i/api/graphql/HomeTimeline"):
                b = graphql_json.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif self.path == "/mse":
                b = html_mse.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif self.path == "/cdn/alpha_stream_1.m4s":
                self._send_bin(seg1)
            elif self.path == "/cdn/beta_target_2.m4s":
                self._send_bin(seg2)
            elif self.path == "/cdn/gamma_stream_3.m4s":
                self._send_bin(seg3)
            else:
                self.send_response(404)
                self.end_headers()

        def _send_bin(self, data: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockSiteHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})

            # Inject page_hook.js BEFORE any page script runs
            page.add_init_script(page_hook_js)
            page.goto(f"http://127.0.0.1:{port}/twitter", wait_until="networkidle")
            # Inject content_overlay.js (simulating ISOLATED content script)
            page.evaluate(overlay_js)
            page.wait_for_timeout(300)

            # Hover ONLY video #3 and click its pinpoint pill!
            dispatched = page.evaluate("""() => {
              let captured = null;
              window.addEventListener('kestrel:pinpoint-dispatched', (e) => { captured = e.detail; });
              const v3 = document.getElementById('v3');
              window.__KESTREL_OVERLAY_API__.clickPillForVideo(v3);
              return captured;
            }""")
            assert dispatched is not None
            assert dispatched["media"]["bestUrl"] == "https://video.twimg.com/ext_tw_video/33333333/pu/vid/1920x1080/video_THREE_TARGET.mp4"
            assert dispatched["media"]["postId"] == "300000000003"
            assert dispatched["media"]["author"] == "@kestrel_target"

            # Verify Video #1 resolves strictly to video_ONE.mp4
            v1_info = page.evaluate("() => window.__KESTREL_OVERLAY_API__.resolveMediaForVideo(document.getElementById('v1'))")
            assert v1_info["bestUrl"].endswith("video_ONE.mp4")

            # Test 2: Unknown multi-video MSE site (3 simultaneous blob: videos) -> 64-byte micro-hash attribution!
            page.goto(f"http://127.0.0.1:{port}/mse", wait_until="networkidle")
            page.evaluate(overlay_js)
            page.wait_for_timeout(400)

            m2_dispatched = page.evaluate("""() => {
              let captured = null;
              window.addEventListener('kestrel:pinpoint-dispatched', (e) => { captured = e.detail; });
              const m2 = document.getElementById('m2');
              window.__KESTREL_OVERLAY_API__.clickPillForVideo(m2);
              return captured;
            }""")
            assert m2_dispatched is not None
            assert m2_dispatched["media"]["attributionLayer"] == "mse_64b"
            assert m2_dispatched["media"]["bestUrl"].endswith("/cdn/beta_target_2.m4s")

            m1_info = page.evaluate("() => window.__KESTREL_OVERLAY_API__.resolveMediaForVideo(document.getElementById('m1'))")
            assert m1_info["bestUrl"].endswith("/cdn/alpha_stream_1.m4s")
            m3_info = page.evaluate("() => window.__KESTREL_OVERLAY_API__.resolveMediaForVideo(document.getElementById('m3'))")
            assert m3_info["bestUrl"].endswith("/cdn/gamma_stream_3.m4s")

            browser.close()
    finally:
        srv.shutdown()


def test_youtube_watch_and_home_feed_pinpoint() -> None:
    page_hook_js = (EXT_DIST / "page_hook.js").read_text(encoding="utf-8")
    overlay_js = (EXT_DIST / "content_overlay.js").read_text(encoding="utf-8")

    watch_html = """<!doctype html><html><head><title>Sample Video Title - YouTube</title></head><body>
      <h1 class="ytd-watch-metadata"><yt-formatted-string>Sample Video Title</yt-formatted-string></h1>
      <ytd-watch-metadata><ytd-channel-name><a href="/@TestChannel">TestChannel</a></ytd-channel-name></ytd-watch-metadata>
      <video id="yt-main" src="blob:https://www.youtube.com/fake-sabr" style="width:640px;height:360px;display:block"></video>
    </body></html>"""

    home_html = """<!doctype html><html><head><title>YouTube</title></head><body>
      <ytd-rich-item-renderer>
        <a id="video-title-link" href="/watch?v=aaaaaaaaaaa">Video A</a>
        <ytd-channel-name><a>ChanA</a></ytd-channel-name>
        <video id="card-vid-1" src="blob:https://www.youtube.com/a" style="width:320px;height:180px;display:block"></video>
      </ytd-rich-item-renderer>
      <ytd-rich-item-renderer>
        <a id="video-title-link" href="/watch?v=bbbbbbbbbbb">Video B Target</a>
        <ytd-channel-name><a>ChanB</a></ytd-channel-name>
        <video id="card-vid-2" src="blob:https://www.youtube.com/b" style="width:320px;height:180px;display:block"></video>
      </ytd-rich-item-renderer>
      <ytd-rich-item-renderer>
        <a id="video-title-link" href="/watch?v=ccccccccccc">Video C</a>
        <ytd-channel-name><a>ChanC</a></ytd-channel-name>
        <video id="card-vid-3" src="blob:https://www.youtube.com/c" style="width:320px;height:180px;display:block"></video>
      </ytd-rich-item-renderer>
    </body></html>"""

    def handle_yt_route(route) -> None:
        url = route.request.url
        body = watch_html if "/watch" in url else home_html
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route("https://www.youtube.com/**", handle_yt_route)
            page.add_init_script(page_hook_js)

            # 1) YouTube Watch Page with blob: SABR <video>
            page.goto("https://www.youtube.com/watch?v=dQw4w9WgXcQ", wait_until="domcontentloaded")
            page.evaluate(overlay_js)
            page.wait_for_timeout(200)

            watch_res = page.evaluate("""() => {
              let captured = null;
              window.addEventListener('kestrel:pinpoint-dispatched', (e) => { captured = e.detail; });
              const vid = document.getElementById('yt-main');
              const info = window.__KESTREL_OVERLAY_API__.resolveMediaForVideo(vid);
              window.__KESTREL_OVERLAY_API__.clickPillForVideo(vid);
              const pill = window.__KESTREL_OVERLAY_API__.getHoveredPillState();
              return { info, captured, pill };
            }""")
            assert watch_res["info"]["id"] == "yt_dQw4w9WgXcQ"
            assert watch_res["info"]["mediaType"] == "ytdlp"
            assert watch_res["info"]["attributionLayer"] == "platform_dom"
            assert watch_res["info"]["bestUrl"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            assert watch_res["pill"]["visible"] is True
            assert watch_res["pill"]["layer"] == "YT-DLP"
            assert watch_res["captured"]["formatId"]
            assert watch_res["captured"]["media"]["id"] == "yt_dQw4w9WgXcQ"

            # 2) YouTube Home Feed Grid: clicking card #2 must target ONLY bbbbbbbbbbb
            page.goto("https://www.youtube.com/", wait_until="domcontentloaded")
            page.evaluate(overlay_js)
            page.wait_for_timeout(200)

            home_res = page.evaluate("""() => {
              let captured = null;
              window.addEventListener('kestrel:pinpoint-dispatched', (e) => { captured = e.detail; });
              const vid2 = document.getElementById('card-vid-2');
              window.__KESTREL_OVERLAY_API__.clickPillForVideo(vid2);
              return captured;
            }""")
            assert home_res["media"]["id"] == "yt_bbbbbbbbbbb"
            assert home_res["media"]["bestUrl"] == "https://www.youtube.com/watch?v=bbbbbbbbbbb"
            assert home_res["media"]["title"] == "Video B Target"
        finally:
            browser.close()


def test_non_com_embed_hls_xhr_extm3u_sniff() -> None:
    page_hook_js = (EXT_DIST / "page_hook.js").read_text(encoding="utf-8")
    overlay_js = (EXT_DIST / "content_overlay.js").read_text(encoding="utf-8")

    master_m3u8 = "\n".join(
        [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            "#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1920x1080",
            "/cdn/1080.m3u8",
            "#EXT-X-STREAM-INF:BANDWIDTH=1200000,RESOLUTION=1280x720",
            "/cdn/720.m3u8",
        ]
    )
    embed_html = """<!doctype html><html><head><title>Embed Mirror - Example</title></head><body>
      <video id="v-embed" src="blob:https://embed.example.to/1111-2222" style="width:640px;height:360px;display:block"></video>
      <script>
        setTimeout(() => {
          const xhr = new XMLHttpRequest();
          xhr.open("GET", "https://embed.example.to/cdn/master.txt", true);
          xhr.responseType = "text";
          xhr.send();
        }, 50);
      </script>
    </body></html>"""

    def handle_embed_route(route) -> None:
        u = route.request.url
        if "master.txt" in u:
            route.fulfill(status=200, content_type="text/plain", body=master_m3u8)
        else:
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=embed_html)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route("https://embed.example.to/**", handle_embed_route)
            page.add_init_script(page_hook_js)
            page.goto("https://embed.example.to/e/vid999", wait_until="domcontentloaded")
            page.evaluate(overlay_js)
            page.wait_for_timeout(350)

            res = page.evaluate("""() => {
              let captured = null;
              window.addEventListener('kestrel:pinpoint-dispatched', (e) => { captured = e.detail; });
              const vid = document.getElementById('v-embed');
              const info = window.__KESTREL_OVERLAY_API__.resolveMediaForVideo(vid);
              window.__KESTREL_OVERLAY_API__.clickPillForVideo(vid);
              const pill = window.__KESTREL_OVERLAY_API__.getHoveredPillState();
              return { info, captured, pill };
            }""")
            assert res["info"]["mediaType"] == "hls"
            assert res["info"]["attributionLayer"] == "stream_sniff"
            assert res["info"]["bestUrl"] == "https://embed.example.to/cdn/master.txt"
            assert len(res["info"]["variants"]) >= 3
            assert any(v.get("resolution") == "1080p" for v in res["info"]["variants"])
            assert res["pill"]["layer"] == "HLS-SNIFF"
            assert res["captured"]["media"]["bestUrl"] == "https://embed.example.to/cdn/master.txt"
        finally:
            browser.close()
