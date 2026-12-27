import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: process.env.CLOUD_EXPORT === "1" ? "export" :
    process.env.DOCKER_BUILD === "1" ? "standalone" : undefined,
};

export default nextConfig;
