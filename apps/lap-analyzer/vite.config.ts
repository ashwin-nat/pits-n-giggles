import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const rawBase = env.VITE_BASE_PATH || "/";
  const leadingSlashBase = rawBase.startsWith("/") ? rawBase : `/${rawBase}`;
  const base = leadingSlashBase.endsWith("/") ? leadingSlashBase : `${leadingSlashBase}/`;

  return {
    base,
    plugins: [react(), tailwindcss()],
    // lib-ts/pngt's source, copied by `pnpm sync` (README, "Reading .pngt files"); tsconfig.json has the same path.
    resolve: {
      alias: { pngt: fileURLToPath(new URL("./src/vendor/pngt/index.ts", import.meta.url)) },
    },
  };
});
