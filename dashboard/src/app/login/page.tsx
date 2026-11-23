"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { MessageCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorNote } from "@/components/bits";
import { send } from "@/lib/api";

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
    <main className="flex min-h-dvh items-center justify-center bg-muted/40 px-4 py-10">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <div className="mb-2 flex size-10 items-center justify-center rounded-xl bg-primary text-primary-foreground">
            <MessageCircle className="size-5" />
          </div>
          <CardTitle className="text-lg">Voice-to-Quote dashboard</CardTitle>
          <CardDescription>
            {step === "phone"
              ? "Log in with the WhatsApp number you send voice notes from."
              : `We sent a 6-digit code to your WhatsApp${phoneNo ? ` (${phoneNo})` : ""}.`}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {step === "phone" ? (
            <form onSubmit={askCode} className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="phone">WhatsApp number</Label>
                <Input
                  id="phone"
                  inputMode="tel"
                  autoComplete="tel"
                  placeholder="98765 43210"
                  value={phoneNo}
                  onChange={(e) => setPhoneNo(e.target.value)}
                  required
                  className="h-10 text-base"
                />
              </div>
              <ErrorNote error={error} />
              <Button type="submit" className="h-10 w-full" disabled={busy || phoneNo.trim().length < 10}>
                {busy ? "Sending…" : "Send code on WhatsApp"}
              </Button>
            </form>
          ) : (
            <form onSubmit={verify} className="space-y-4">
              <div className="space-y-1.5">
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
                  className="h-10 text-center font-mono text-lg tracking-[0.4em]"
                />
              </div>
              <ErrorNote error={error} />
              <Button type="submit" className="h-10 w-full" disabled={busy || code.length !== 6}>
                {busy ? "Checking…" : "Log in"}
              </Button>
              <button
                type="button"
                className="w-full text-center text-sm text-muted-foreground underline-offset-4 hover:underline"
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
        </CardContent>
      </Card>
    </main>
  );
}
