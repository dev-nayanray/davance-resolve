import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // In dev, proxy /api to the backend so the frontend and backend share an origin.
  async rewrites() {
    const backend = process.env.BACKEND_URL || "http://localhost:8000";
    return [
      { source: "/api/:path*", destination: `${backend}/:path*` },
    ];
  },
};

export default nextConfig;
