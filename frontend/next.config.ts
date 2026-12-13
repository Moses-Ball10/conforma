import type { NextConfig } from "next";

// The UI only ever talks to the local FastAPI backend (NEXT_PUBLIC_API_BASE).
// No external fonts, analytics or CDNs are used.
const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  devIndicators: false,
  eslint: { ignoreDuringBuilds: true },
  images: { unoptimized: true },
};

export default nextConfig;
