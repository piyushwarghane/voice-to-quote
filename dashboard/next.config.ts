import type { NextConfig } from "next";

// The FastAPI backend. The dashboard proxies /api (and the customer PDF / pay links) to it, so the
// session cookie is first-party on the dashboard's own domain and no CORS is needed.
const BACKEND_URL = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/$/, "");

const nextConfig: NextConfig = {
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
