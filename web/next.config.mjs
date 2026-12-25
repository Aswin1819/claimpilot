/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  devIndicators: false, // keeps the dev badge out of screenshots
  // Next 16 writes an AGENTS.md into the project on `next dev`; this demo doesn't want it.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default nextConfig;
