import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  async redirects() {
    const dev =
      process.env.NODE_ENV === "production"
        ? []
        : [
            // In development the API, its CORS rule and the sign-in cookie are for localhost;
            // 127.0.0.1 is a different site to the browser, so send it to localhost.
            {
              source: "/:path*",
              has: [{ type: "host" as const, value: "127.0.0.1" }],
              destination: "http://localhost:3000/:path*",
              permanent: false,
            },
          ];
    return [...dev, { source: "/", destination: "/files", permanent: false }];
  },
};

export default nextConfig;
