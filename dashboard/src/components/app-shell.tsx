"use client";

import Link from "next/link";
import { Suspense } from "react";
import { usePathname, useRouter } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { FileText, Home, IndianRupee, ListChecks, LogOut, Settings, Users } from "lucide-react";
import { cn } from "@/lib/utils";
import { fetcher, send, type Me } from "@/lib/api";

const NAV = [
  { href: "/", label: "Home", icon: Home },
  { href: "/quotes", label: "Quotes", icon: FileText },
  { href: "/payments", label: "Payments", icon: IndianRupee },
  { href: "/customers", label: "Customers", icon: Users },
  { href: "/rate-card", label: "Rate card", icon: ListChecks },
  { href: "/settings", label: "Settings", icon: Settings },
];

function active(pathname: string | null, href: string) {
  if (pathname === null) return false;
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

// The pathname is request data: components reading it render inside <Suspense> (Cache Components),
// with the same links un-highlighted as the fallback.
function SideNav({ pathname }: { pathname: string | null }) {
  return (
    <>
      {NAV.map(({ href, label, icon: Icon }) => (
        <Link
          key={href}
          href={href}
          className={cn(
            "flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
            active(pathname, href) && "bg-background font-medium text-foreground shadow-sm ring-1 ring-border",
          )}
        >
          <Icon className="size-4" />
          {label}
        </Link>
      ))}
    </>
  );
}

function BottomNav({ pathname }: { pathname: string | null }) {
  return (
    <>
      {NAV.slice(0, 5).map(({ href, label, icon: Icon }) => (
        <Link
          key={href}
          href={href}
          className={cn(
            "flex flex-col items-center gap-0.5 py-2 text-[11px] text-muted-foreground",
            active(pathname, href) && "font-medium text-primary",
          )}
        >
          <Icon className="size-5" />
          {label}
        </Link>
      ))}
    </>
  );
}

function WithPathname({ render }: { render: (pathname: string | null) => React.ReactNode }) {
  return <>{render(usePathname())}</>;
}

function Nav({ kind }: { kind: "side" | "bottom" }) {
  const C = kind === "side" ? SideNav : BottomNav;
  return (
    <Suspense fallback={<C pathname={null} />}>
      <WithPathname render={(p) => <C pathname={p} />} />
    </Suspense>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { mutate } = useSWRConfig();
  const { data: me } = useSWR<Me>("/api/me", fetcher);

  async function logout() {
    try {
      await send("POST", "/api/auth/logout");
    } finally {
      await mutate(() => true, undefined, { revalidate: false }); // drop cached data of this account
      router.replace("/login");
    }
  }

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[220px_1fr]">
      {/* Desktop sidebar */}
      <aside className="sticky top-0 hidden h-dvh flex-col border-r bg-muted/30 p-3 md:flex">
        <div className="px-2 py-3">
          <p className="truncate text-sm font-semibold">{me?.business_name ?? "…"}</p>
          <p className="truncate text-xs text-muted-foreground">Voice-to-Quote</p>
        </div>
        <nav className="mt-2 flex flex-1 flex-col gap-0.5">
          <Nav kind="side" />
        </nav>
        <button
          onClick={logout}
          className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <LogOut className="size-4" /> Log out
        </button>
      </aside>

      {/* Mobile top bar */}
      <header className="sticky top-0 z-20 flex items-center justify-between border-b bg-background/95 px-4 py-3 backdrop-blur md:hidden">
        <p className="truncate text-sm font-semibold">{me?.business_name ?? "Voice-to-Quote"}</p>
        <div className="flex items-center gap-1">
          <Link href="/settings" aria-label="Settings" className="rounded-lg p-2 text-muted-foreground hover:bg-muted">
            <Settings className="size-4" />
          </Link>
          <button onClick={logout} aria-label="Log out" className="rounded-lg p-2 text-muted-foreground hover:bg-muted">
            <LogOut className="size-4" />
          </button>
        </div>
      </header>

      <main className="mx-auto w-full max-w-6xl px-4 pt-5 pb-24 sm:px-6 md:pb-10 md:pt-8">{children}</main>

      {/* Mobile bottom tabs */}
      <nav className="fixed inset-x-0 bottom-0 z-20 grid grid-cols-5 border-t bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden">
        <Nav kind="bottom" />
      </nav>
    </div>
  );
}
