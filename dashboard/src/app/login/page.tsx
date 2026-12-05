"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { MessageCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorNote } from "@/components/bits";
import { Logo } from "@/components/logo";
import { ThemeSwitch } from "@/components/theme-toggle";
import { send } from "@/lib/api";

// Registration happens on WhatsApp; the public site's /register page holds the number and the wa.me link.
const REGISTER_URL = `${process.env.NEXT_PUBLIC_SITE_URL ?? "https://mannchaha.com"}/register`;

export default function LoginPage() {
  const router = useRouter();
  const [step, setStep] = useState<"phone" | "code">("phone");
  const [phoneNo, setPhoneNo] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function askCode(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await send("POST", "/api/auth/request-code", { phone: phoneNo });
      setStep("code");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function verify(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await send("POST", "/api/auth/verify", { phone: phoneNo, code });
      router.replace("/");
      router.refresh();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <main className="relative flex min-h-dvh flex-col bg-frame">
      <div className="pointer-events-none absolute inset-x-0 top-0 h-[60vh] bg-linear-to-b from-primary/25 via-primary/5 to-transparent" aria-hidden />
      <header className="relative flex items-center justify-between px-5 py-4 sm:px-8">
        <Logo />
        <ThemeSwitch />
      </header>

      <div className="relative flex flex-1 items-start justify-center px-4 pt-6 pb-12 sm:items-center sm:pt-0">
        <div className="w-full max-w-md rounded-xl bg-background px-6 py-10 shadow-float sm:px-12 sm:py-14">
          <div className="mx-auto mb-6 flex size-14 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-lift">
            <MessageCircle className="size-6" strokeWidth={2.5} />
          </div>
          <h1 className="text-center text-3xl font-extrabold tracking-tight sm:text-4xl">
            {step === "phone" ? "Log in to Mannchaha" : "Enter your code"}
          </h1>
          <p className="mt-3 text-center text-sm text-muted-foreground">
            {step === "phone"
              ? "Use the WhatsApp number you send voice notes from."
              : `We sent a 6-digit code to your WhatsApp${phoneNo ? ` (${phoneNo})` : ""}.`}
          </p>

          <div className="mt-8">
            {step === "phone" ? (
              <form onSubmit={askCode} className="space-y-5">
                <div className="space-y-2">
                  <Label htmlFor="phone">WhatsApp number</Label>
                  <Input
                    id="phone"
                    inputMode="tel"
                    autoComplete="tel"
                    placeholder="98765 43210"
                    value={phoneNo}
                    onChange={(e) => setPhoneNo(e.target.value)}
                    required
                    className="h-12 text-base"
                  />
                </div>
                <ErrorNote error={error} />
                <Button type="submit" size="lg" className="w-full" disabled={busy || phoneNo.trim().length < 10}>
                  {busy ? "Sending…" : "Send code on WhatsApp"}
                </Button>
                <p className="text-center text-sm text-muted-foreground">
                  New to Mannchaha?{" "}
                  <a
                    href={REGISTER_URL}
                    className="font-bold text-foreground underline-offset-4 hover:text-brand-ink hover:underline"
                  >
                    Register on WhatsApp
                  </a>
                </p>
              </form>
            ) : (
              <form onSubmit={verify} className="space-y-5">
                <div className="space-y-2">
                  <Label htmlFor="code">Code</Label>
                  <Input
                    id="code"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    placeholder="123456"
                    value={code}
                    onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                    required
                    autoFocus
                    className="h-14 text-center font-mono text-2xl tracking-[0.4em]"
                  />
                </div>
                <ErrorNote error={error} />
                <Button type="submit" size="lg" className="w-full" disabled={busy || code.length !== 6}>
                  {busy ? "Checking…" : "Log in"}
                </Button>
                <button
                  type="button"
                  className="w-full text-center text-sm font-bold text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
                  onClick={() => {
                    setStep("phone");
                    setCode("");
                    setError(null);
                  }}
                >
                  Use a different number / send again
                </button>
              </form>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}
