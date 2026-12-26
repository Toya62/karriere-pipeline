import { defineConfig, loadEnv } from "vite";

// The app is served by FastAPI at /app/, with hashed assets under /app/assets/.
export default defineConfig(({ mode }) => {
  const envDir = "../";
  const env = loadEnv(mode, envDir, ["VITE_", "GOOGLE_"]);
  const googleClientId =
    env.VITE_GOOGLE_CLIENT_ID ||
    env.GOOGLE_CLIENT_ID ||
    (typeof process !== "undefined" && (process.env.VITE_GOOGLE_CLIENT_ID || process.env.GOOGLE_CLIENT_ID)) ||
    "";

  const isCfPages =
    env.CF_PAGES === "1" ||
    env.WORKERS_CI === "1" ||
    env.VITE_BASE === "/" ||
    (typeof process !== "undefined" &&
      (process.env.CF_PAGES === "1" || process.env.WORKERS_CI === "1" || process.env.VITE_BASE === "/"));
  const apiBase = (
    env.VITE_API_BASE ||
    (typeof process !== "undefined" && process.env.VITE_API_BASE) ||
    ""
  ).replace(/\/+$/, "");

  return {
    base: env.VITE_BASE || (isCfPages ? "/" : "/app/"),
    envDir,
    build: {
      outDir: isCfPages ? "dist" : "../dashboard/app",
      emptyOutDir: true,
      sourcemap: false,
    },
    define: {
      "import.meta.env.VITE_GOOGLE_CLIENT_ID": JSON.stringify(googleClientId),
      "import.meta.env.VITE_API_BASE": JSON.stringify(apiBase),
    },
    server: {
      port: 5173,
      proxy: {
        "/api": "http://127.0.0.1:8000",
        "/applications": "http://127.0.0.1:8000",
        "/style.css": "http://127.0.0.1:8000",
      },
    },
  };
});
