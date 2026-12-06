import { access, readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

// Production Content-Security-Policy (security finding F7). Dev is left unrestricted because Vite
// HMR and React Refresh rely on inline scripts and a WebSocket.
// - 'wasm-unsafe-eval': ONNX Runtime Web compiles its WASM backend in the inference worker.
// - Fonts (Fraunces, Plus Jakarta Sans) are bundled from @fontsource-variable packages and served same-origin.
const cspDirectives = [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "worker-src 'self'",
  "connect-src 'self'",
  "img-src 'self' blob: data:",
  "style-src 'self'",
  "font-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
];
// frame-ancestors is ignored in <meta> policies, so it is only sent as a response header.
const cspHeader = [...cspDirectives, "frame-ancestors 'none'"].join("; ");

/**
 * Adds the CSP as a <meta> tag to the built index.html. A static host must still send the header
 * form (with frame-ancestors) for the page and for the inference worker script, because dedicated
 * workers do not inherit a <meta> policy.
 */
function productionCsp(): Plugin {
  return {
    name: "panel-reader-production-csp",
    apply: "build",
    transformIndexHtml() {
      return [{ tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: cspDirectives.join("; ") }, injectTo: "head-prepend" }];
    },
  };
}

/** Public path of the third-party notices; linked from the browser-provider credit in FrameEditor. */
export const THIRD_PARTY_NOTICES_PATH = "/THIRD_PARTY_NOTICES.txt";
const thirdPartyNoticesSource = fileURLToPath(new URL("../THIRD_PARTY_NOTICES.md", import.meta.url));

/**
 * Serves the repository-root THIRD_PARTY_NOTICES.md (the single source of truth) at a stable path:
 * read on each request in dev, emitted into dist for builds (and therefore `vite preview`). The
 * `.txt` name makes static hosts send text/plain so browsers display it instead of downloading.
 */
function thirdPartyNotices(): Plugin {
  return {
    name: "panel-reader-third-party-notices",
    configureServer(server) {
      server.middlewares.use(THIRD_PARTY_NOTICES_PATH, (request, response, next) => {
        if (request.method !== "GET" && request.method !== "HEAD") return next();
        readFile(thirdPartyNoticesSource, "utf8").then((text) => {
          response.setHeader("Content-Type", "text/plain; charset=utf-8");
          response.setHeader("X-Content-Type-Options", "nosniff");
          response.end(request.method === "HEAD" ? undefined : text);
        }, next);
      });
    },
    async generateBundle() {
      this.addWatchFile(thirdPartyNoticesSource);
      let source: string;
      try {
        source = await readFile(thirdPartyNoticesSource, "utf8");
      } catch {
        this.error(`THIRD_PARTY_NOTICES.md is required for the build (expected at ${thirdPartyNoticesSource}).`);
      }
      // A UTF-8 byte-order mark makes browsers decode the text correctly even when a static host
      // sends text/plain without a charset (as `vite preview` does).
      this.emitFile({ type: "asset", fileName: THIRD_PARTY_NOTICES_PATH.slice(1), source: `\uFEFF${source}` });
    },
  };
}

const modelsPublicDir = fileURLToPath(new URL("./public/models/", import.meta.url));
const modelRegistrySource = fileURLToPath(new URL("../models/registry.json", import.meta.url));

/**
 * Build-time guard for OWNER_DECISIONS 31: warns (never fails) when the build copies an ONNX whose
 * models/registry.json entry has licence.usage == "personal-only" into dist. Such a build must not
 * be served beyond localhost or distributed.
 */
function personalOnlyModelWarning(): Plugin {
  return {
    name: "panel-reader-personal-only-model-warning",
    apply: "build",
    async buildStart() {
      let entries: Array<{ key?: string; file?: string; licence?: { usage?: string; spdx?: string } }>;
      try {
        entries = JSON.parse(await readFile(modelRegistrySource, "utf8")).entries ?? [];
      } catch {
        return; // registry unreadable: nothing to check
      }
      for (const entry of entries) {
        if (entry.licence?.usage !== "personal-only" || typeof entry.file !== "string") continue;
        try {
          await access(new URL(entry.file, `file://${modelsPublicDir}`));
        } catch {
          continue; // model not installed, so it is not emitted
        }
        this.warn(
          `models/${entry.file} (registry entry "${entry.key}", ${entry.licence.spdx ?? "unknown licence"}) is licensed personal-only ` +
            "and is being copied into dist/. Do not serve this build beyond localhost or distribute it (OWNER_DECISIONS 31).",
        );
      }
    },
  };
}

const apiProxyTarget = process.env.PANEL_READER_API_PROXY ?? "http://127.0.0.1:8080";

export default defineConfig({
  plugins: [react(), productionCsp(), thirdPartyNotices(), personalOnlyModelWarning()],
  build: {
    // Never inline fonts as data: URIs; the production CSP only allows same-origin font files.
    assetsInlineLimit: (filePath) => (/\.woff2?$/.test(filePath) ? false : undefined),
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": apiProxyTarget,
    },
  },
  preview: {
    host: "127.0.0.1",
    proxy: {
      "/api": apiProxyTarget,
    },
    // `vite preview` serves the production build, so it sends the full header policy.
    headers: {
      "Content-Security-Policy": cspHeader,
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  },
});
