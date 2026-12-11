import type { NextConfig } from "next";

const backend = new URL(process.env.FRIDAY_BACKEND_URL || "http://127.0.0.1:8000");
if (!["http:", "https:"].includes(backend.protocol) || backend.username || backend.password ||
    backend.pathname !== "/" || backend.search || backend.hash) {
  throw new Error("FRIDAY_BACKEND_URL must be an HTTP or HTTPS origin.");
}

const nextConfig: NextConfig = {
  agentRules: false,
  ...(process.env.NEXT_PUBLIC_FRIDAY_CLOUD === "1" ? { output: "export" } : {
    async headers() {
      return [{
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      }, {
        source: "/sw.js",
        headers: [{ key: "Cache-Control", value: "no-cache" }],
      }];
    },
    async rewrites() {
      return [{ source: "/api/:path*", destination: backend.origin + "/api/:path*" }];
    },
  }),
  experimental: {
    agentUpgrade: false,
  },
};

export default nextConfig;
