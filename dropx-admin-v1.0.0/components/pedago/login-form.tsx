"use client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError, apiRequest, messageForError, prepareApiSession } from "@/lib/api-client";
import { AlertTriangle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [wakingServer, setWakingServer] = useState(false);

  useEffect(() => {
    let mounted = true;
    const delay = window.setTimeout(() => {
      if (mounted) setWakingServer(true);
    }, 2500);
    void prepareApiSession()
      .catch(() => undefined)
      .finally(() => {
        window.clearTimeout(delay);
        if (mounted) setWakingServer(false);
      });
    return () => {
      mounted = false;
      window.clearTimeout(delay);
    };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const session = await apiRequest<{ detail: string; must_change_password: boolean }>("auth/login/", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      const requestedPath = new URLSearchParams(window.location.search).get("returnTo");
      const destination = session.must_change_password
        ? "/auth/split/reset-password?firstLogin=1"
        : requestedPath?.startsWith("/") && !requestedPath.startsWith("//")
          ? requestedPath
          : "/dashboard";
      router.replace(destination);
      router.refresh();
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 401) {
        setError("L’adresse e-mail ou le mot de passe est incorrect.");
      } else {
        setError(messageForError(cause));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {error && (
        <div
          className="mb-4 flex gap-2.5 rounded-lg border border-destructive/25 bg-destructive/8 p-3 text-sm text-destructive"
          role="alert"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}
      <form onSubmit={submit} className="space-y-4">
        <Input
          label="Adresse e-mail professionnelle"
          type="email"
          placeholder="nom@emsp.ci"
          autoComplete="username"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <Input
          label="Mot de passe"
          type="password"
          placeholder="••••••••"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <div className="flex justify-end text-sm">
          <Link href="/auth/split/forgot-password" className="text-primary hover:underline">
            Mot de passe oublié ?
          </Link>
        </div>
        <Button type="submit" className="w-full" isLoading={busy}>
          Se connecter
        </Button>
        {wakingServer && (
          <p className="text-center text-xs text-muted-foreground" role="status">
            Le serveur se réveille après une période d’inactivité. La première connexion peut prendre environ une minute.
          </p>
        )}
      </form>
    </>
  );
}
