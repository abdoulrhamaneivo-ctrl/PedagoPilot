"use client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError, apiRequest, messageForError } from "@/lib/api-client";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore, type FormEvent } from "react";

type Feedback = { kind: "success" | "error"; text: string };

function subscribeToLocation(callback: () => void) {
  window.addEventListener("popstate", callback);
  return () => window.removeEventListener("popstate", callback);
}

function useLocationSearch() {
  return useSyncExternalStore(
    subscribeToLocation,
    () => window.location.search,
    () => "",
  );
}

function FormFeedback({ feedback }: { feedback: Feedback | null }) {
  if (!feedback) return null;
  const success = feedback.kind === "success";
  const Icon = success ? CheckCircle2 : AlertTriangle;
  return (
    <div
      className={`flex gap-2.5 rounded-lg border p-3 text-sm ${success ? "border-success/25 bg-success/8 text-success" : "border-destructive/25 bg-destructive/8 text-destructive"}`}
      role={success ? "status" : "alert"}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <span>{feedback.text}</span>
    </div>
  );
}

export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      const response = await apiRequest<{ detail: string; email_configured: boolean }>(
        "auth/password/reset/",
        { method: "POST", body: JSON.stringify({ email }) },
      );
      setFeedback({
        kind: "success",
        text: response.email_configured
          ? "Si cette adresse correspond à un compte actif, un lien de réinitialisation vient d’être envoyé. Vérifiez aussi vos courriers indésirables."
          : "La demande est enregistrée, mais l’envoi d’e-mails n’est pas encore configuré. Contactez l’administrateur EMSP pour rétablir votre accès.",
      });
    } catch (cause) {
      setFeedback({ kind: "error", text: messageForError(cause) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <FormFeedback feedback={feedback} />
      <form onSubmit={(event) => void submit(event)} className="space-y-4">
        <Input
          label="Adresse e-mail professionnelle"
          type="email"
          autoComplete="email"
          placeholder="nom@emsp.ci"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <Button type="submit" className="w-full" isLoading={busy}>
          Envoyer le lien de réinitialisation
        </Button>
      </form>
    </>
  );
}

export function ResetPasswordForm() {
  const router = useRouter();
  const locationSearch = useLocationSearch();
  const resetParams = new URLSearchParams(locationSearch);
  const firstLogin = resetParams.get("firstLogin") === "1";
  const uid = resetParams.get("uid") ?? "";
  const token = resetParams.get("token") ?? "";
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFeedback(null);
    if (newPassword !== confirmPassword) {
      setFeedback({ kind: "error", text: "Les deux nouveaux mots de passe ne correspondent pas." });
      return;
    }
    setBusy(true);
    try {
      if (firstLogin) {
        await apiRequest("auth/password/change/", {
          method: "POST",
          body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
        });
        router.replace("/dashboard");
        router.refresh();
      } else {
        if (!uid || !token) {
          setFeedback({
            kind: "error",
            text: "Le lien est incomplet. Demandez un nouveau lien depuis la page de connexion.",
          });
          return;
        }
        await apiRequest("auth/password/reset/confirm/", {
          method: "POST",
          body: JSON.stringify({ uid, token, new_password: newPassword }),
        });
        setFeedback({ kind: "success", text: "Votre mot de passe a été modifié. Vous pouvez vous connecter." });
        window.setTimeout(() => router.replace("/auth/split/login?passwordReset=1"), 1100);
      }
    } catch (cause) {
      const text = cause instanceof ApiError && cause.status === 401
        ? "Le mot de passe provisoire saisi est incorrect."
        : messageForError(cause);
      setFeedback({ kind: "error", text });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <FormFeedback feedback={feedback} />
      <form onSubmit={(event) => void submit(event)} className="space-y-4">
        {firstLogin && (
          <Input
            label="Mot de passe provisoire actuel"
            type="password"
            autoComplete="current-password"
            required
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
          />
        )}
        <Input
          label="Nouveau mot de passe"
          type="password"
          autoComplete="new-password"
          minLength={6}
          required
          value={newPassword}
          onChange={(event) => setNewPassword(event.target.value)}
          hint="Le serveur vérifie également que le mot de passe n’est pas courant."
        />
        <Input
          label="Confirmer le nouveau mot de passe"
          type="password"
          autoComplete="new-password"
          minLength={6}
          required
          value={confirmPassword}
          onChange={(event) => setConfirmPassword(event.target.value)}
        />
        <Button type="submit" className="w-full" isLoading={busy}>
          {firstLogin ? "Définir mon mot de passe" : "Réinitialiser le mot de passe"}
        </Button>
      </form>
      {!firstLogin && (
        <p className="text-xs text-muted-foreground">Le lien est à usage unique et expire après 30 minutes.</p>
      )}
      <p className="text-sm text-muted-foreground">
        <Link href="/auth/split/login" className="text-primary hover:underline">
          Retour à la connexion
        </Link>
      </p>
    </>
  );
}
