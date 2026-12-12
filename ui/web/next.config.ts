import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  // Proxy /api/* to the FastAPI service when running inside the Docker
  // network. In local dev (`pnpm dev`), this hostname won't resolve and
  // requests fall through; the api.ts client uses CORS to localhost:8000
  // instead. The docker-compose service name is `yt-ui-api`.
  async rewrites() {
    return [
      { source: "/api/:path*", destination: "http://yt-ui-api:8000/api/:path*" },
    ];
  },
};

export default nextConfig;
