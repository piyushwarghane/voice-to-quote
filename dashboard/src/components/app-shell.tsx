"use client";

import Link from "next/link";
import { Suspense } from "react";
import { usePathname, useRouter } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { FileText, Home, IndianRupee, ListChecks, LogOut, Settings, Users } from "lucide-react";
import { cn } from "@/lib/utils";
import { fetcher, send, type Me } from "@/lib/api";
import { Logo, LogoMark } from "@/components/logo";
import { ThemeButton, ThemeSwitch } from "@/components/theme-toggle";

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
      {NAV.map(({ href, label, icon: Icon }) => {
        const on = active(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={on ? "page" : undefined}
            className={cn(
              "group flex items-center gap-4 rounded-md px-3 py-2.5 text-[15px] font-bold text-muted-foreground transition-colors hover:text-foreground",
              on && "bg-surface-hover text-foreground",
            )}
          >
            <Icon className={cn("size-5", on && "text-brand-ink")} strokeWidth={on ? 2.5 : 2} />
            {label}
          </Link>
        );
      })}
    </>
  );
}

function BottomNav({ pathname }: { pathname: string | null }) {
  return (
    <>
      {NAV.slice(0, 5).map(({ href, label, icon: Icon }) => {
        const on = active(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={on ? "page" : undefined}
            className={cn(
              "flex flex-col items-center gap-1 pt-2.5 pb-2 text-[10px] font-medium text-muted-foreground transition-colors",
              on && "font-bold text-foreground",
            )}
          >
            <Icon className={cn("size-[22px]", on && "text-brand-ink")} strokeWidth={on ? 2.5 : 2} />
            {label}
          </Link>
        );
      })}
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

function initials(name?: string) {
  const parts = (name ?? "").trim().split(/\s+/).filter(Boolean);
  return (parts.length ? parts.slice(0, 2).map((p) => p[0]) : ["M"]).join("").toUpperCase();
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
    <div className="min-h-dvh bg-background md:grid md:h-dvh md:grid-cols-[248px_1fr] md:gap-2 md:bg-frame md:p-2 lg:grid-cols-[280px_1fr]">
      {/* Desktop sidebar: two stacked panels, like a media app's library */}
      <aside className="hidden min-h-0 flex-col gap-2 md:flex">
        <div className="rounded-lg bg-background px-3 py-4">
          <Link href="/" className="mb-4 flex px-3">
            <Logo />
          </Link>
          <nav className="flex flex-col gap-0.5">
            <Nav kind="side" />
          </nav>
        </div>

        <div className="flex min-h-0 flex-1 flex-col rounded-lg bg-background p-3">
          <div className="flex items-center gap-3 rounded-md p-2">
            <span className="flex size-11 shrink-0 items-center justify-center rounded-full bg-surface-hover text-sm font-extrabold">
              {initials(me?.owner_name || me?.business_name)}
            </span>
            <div className="min-w-0">
              <p className="truncate text-sm font-bold">{me?.business_name ?? "…"}</p>
              <p className="truncate text-xs text-muted-foreground">{me?.owner_name || "Contractor"}</p>
            </div>
          </div>
          <p className="mt-3 rounded-md bg-surface px-3 py-3 text-xs leading-relaxed text-muted-foreground">
            New quote? Send a <span className="font-bold text-foreground">voice note</span> on WhatsApp. It shows up here.
          </p>
          <div className="mt-auto flex items-center justify-between gap-2 pt-4">
            <ThemeSwitch />
            <button
              onClick={logout}
              className="flex items-center gap-2 rounded-full px-3 py-2 text-xs font-bold text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground"
            >
              <LogOut className="size-4" /> Log out
            </button>
          </div>
        </div>
      </aside>

      {/* Mobile top bar */}
      <header className="sticky top-0 z-20 flex items-center justify-between bg-background/90 px-4 py-2.5 backdrop-blur-md md:hidden">
        <Link href="/" className="flex min-w-0 items-center gap-2.5">
          <LogoMark className="size-7" />
          <span className="truncate text-base font-extrabold tracking-tight">{me?.business_name ?? "Mannchaha"}</span>
        </Link>
        <div className="flex items-center">
          <ThemeButton />
          <Link href="/settings" aria-label="Settings" className="flex size-9 items-center justify-center rounded-full text-muted-foreground hover:bg-surface-hover hover:text-foreground">
            <Settings className="size-4" />
          </Link>
          <button onClick={logout} aria-label="Log out" className="flex size-9 items-center justify-center rounded-full text-muted-foreground hover:bg-surface-hover hover:text-foreground">
            <LogOut className="size-4" />
          </button>
        </div>
      </header>

      {/* Main panel: scrolls on its own on desktop, with a soft green wash at the top */}
      <div className="scrollbar-thin relative min-h-0 md:overflow-y-auto md:rounded-lg md:bg-background">
        <div className="pointer-events-none absolute inset-x-0 top-0 h-80 bg-linear-to-b from-primary/15 to-transparent dark:from-primary/20" aria-hidden />
        <main className="relative mx-auto w-full max-w-6xl px-4 pt-4 pb-28 sm:px-6 md:px-8 md:pt-8 md:pb-12">
          {children}
        </main>
      </div>

      {/* Mobile bottom tabs */}
      <nav className="fixed inset-x-0 bottom-0 z-20 grid grid-cols-5 bg-linear-to-t from-background via-background to-background/85 pb-[env(safe-area-inset-bottom)] backdrop-blur-md md:hidden">
        <Nav kind="bottom" />
      </nav>
    </div>
  );
}
