import { NextRequest, NextResponse } from "next/server";

/**
 * /w/:workspace/... selects the active workspace for web pages: remember the
 * id/slug in a cookie and redirect to the same page without the prefix.
 */
export function proxy(request: NextRequest) {
  const url = request.nextUrl;
  const match = url.pathname.match(/^\/w\/([^/]+)(\/.*)?$/);
  if (!match) return NextResponse.next();
  const workspace = decodeURIComponent(match[1] || "").trim();
  const destination = match[2] && match[2].startsWith("/") ? match[2] : "/";
  const response = NextResponse.redirect(new URL(`${destination}${url.search}`, request.url));
  if (workspace) {
    response.cookies.set("wraith_workspace", workspace, {
      path: "/",
      maxAge: 60 * 60 * 24 * 365,
      sameSite: "lax",
    });
  }
  return response;
}

export const config = {
  matcher: ["/w/:path*"],
};
