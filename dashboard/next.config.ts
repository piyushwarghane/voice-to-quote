import type { NextConfig } from "next";

// The FastAPI backend. The dashboard proxies /api (and the customer PDF / pay links) to it, so the
// session cookie is first-party on the dashboard's own domain and no CORS is needed.
const BACKEND_URL = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/$/, "");

const nextConfig: NextConfig = {
  // The Docker image (dashboard/Dockerfile) sets NEXT_OUTPUT=standalone; local builds stay as they are
  // (standalone output wants symlink rights on Windows).
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` },
      { source: "/q/:path*", destination: `${BACKEND_URL}/q/:path*` },
      { source: "/pay/:path*", destination: `${BACKEND_URL}/pay/:path*` },
    ];
  },
};

export default nextConfig;
