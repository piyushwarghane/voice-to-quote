import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Optimistic check only: no cookie -> login page. The backend validates the session on every /api call
// (a stale cookie gets a 401 and the client sends the user to /login).
export function proxy(request: NextRequest) {
  const hasSession = request.cookies.has("vq_session");
  const { pathname } = request.nextUrl;
  if (!hasSession && pathname !== "/login") {
    return NextResponse.redirect(new URL("/login", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|q/|pay/|_next/static|_next/image|favicon.ico|manifest.webmanifest|.*\\.(?:svg|png|ico)$).*)"],
};
