import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { build } from "vite";
import react from "@vitejs/plugin-react";

const result = await build({
  configFile: false,
  publicDir: false,
  plugins: [react()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    lib: { entry: resolve("src/demo/entry.tsx"), name: "MarginDemo", formats: ["iife"] },
    write: false,
    cssCodeSplit: false,
  },
});
const parts = [result].flat().flatMap((bundle) => bundle.output);
const script = parts.find((chunk) => chunk.type === "chunk")?.code;
const css = parts.find((chunk) => chunk.fileName.endsWith(".css"))?.source;
if (!script || !css || parts.filter((chunk) => chunk.type === "chunk").length !== 1)
  throw Error("Expected one JS bundle and styles");
const code = script.replace(/<\/script/gi, "<\\/script");
const allow = (text) => "'sha384-" + createHash("sha384").update(text).digest("base64") + "'";
const notices = (await readFile("../THIRD_PARTY_NOTICES.md", "utf8"))
  .replaceAll("&", "&amp;")
  .replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;");
await mkdir("offline", { recursive: true });
await writeFile(
  "offline/Margin-Demo.html",
  `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${allow(css)}; script-src ${allow(code)}; connect-src 'none'; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'"><title>Margin · Virtual F100C1</title><style>${css}</style></head><body><div id="root"></div><template id="third-party-notices"><pre>${notices}</pre></template><script>${code}</script></body></html>`,
);
