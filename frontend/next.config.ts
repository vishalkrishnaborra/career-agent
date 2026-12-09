import type { NextConfig } from "next";

const backend = new URL(process.env.FRIDAY_BACKEND_URL || "http://127.0.0.1:8000");
if (!["http:", "https:"].includes(backend.protocol) || backend.username || backend.password ||
    backend.pathname !== "/" || backend.search || backend.hash) {
  throw new Error("FRIDAY_BACKEND_URL must be an HTTP or HTTPS origin.");
}

const nextConfig: NextConfig = {
  agentRules: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: backend.origin + "/api/:path*" }];
  },
  experimental: {
    agentUpgrade: false,
  },
};

export default nextConfig;
