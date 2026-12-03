import { createRequire } from "node:module";
import { cpSync, mkdirSync, rmSync } from "node:fs";
import { resolve } from "node:path";

const require = createRequire(import.meta.url);
const esbuild = require(process.env.ESBUILD_PATH || "esbuild");

const dist = resolve("dist");
rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });

await esbuild.build({
  entryPoints: {
    page_hook: "src/page_hook.ts",
    content_overlay: "src/content_overlay.ts",
    background: "src/background.ts",
    offscreen_relay: "src/offscreen_relay.ts",
    popup: "src/popup.ts",
  },
  bundle: true,
  outdir: dist,
  format: "iife",
  platform: "browser",
  target: ["chrome116", "firefox115"],
  sourcemap: false,
  minify: false,
});

cpSync("src/manifest.json", resolve(dist, "manifest.json"));
cpSync("src/manifest.firefox.json", resolve(dist, "manifest.firefox.json"));
cpSync("src/offscreen.html", resolve(dist, "offscreen.html"));
cpSync("src/popup.html", resolve(dist, "popup.html"));
cpSync("icons", resolve(dist, "icons"), { recursive: true });

console.log("Kestrel extension built cleanly into extension/dist/");
