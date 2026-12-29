const API_URL = process.env.WRAITH_API_INTERNAL_URL || "http://127.0.0.1:8000";
const DOCS_PUBLIC_URL = (process.env.WRAITH_DOCS_PUBLIC_URL || "https://getwraith.github.io/wraith-website").replace(/\/$/, "");

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  env: {
    NEXT_PUBLIC_DOCS_URL: DOCS_PUBLIC_URL,
  },
  async redirects() {
    return [{ source: "/agent", destination: "/connect", permanent: false }];
  },
  async rewrites() {
    return [
      { source: "/.well-known/oauth-authorization-server", destination: `${API_URL}/.well-known/oauth-authorization-server` },
      { source: "/.well-known/oauth-authorization-server/:path*", destination: `${API_URL}/.well-known/oauth-authorization-server/:path*` },
      { source: "/api/:path*", destination: `${API_URL}/api/:path*` },
      { source: "/internal/:path*", destination: `${API_URL}/internal/:path*` },
      { source: "/scim/:path*", destination: `${API_URL}/scim/:path*` },
    ];
  },
};
export default nextConfig;
