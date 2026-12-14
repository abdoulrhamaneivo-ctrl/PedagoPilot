"use client";

import { apiRequest } from "@/lib/api-client";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";

export type Role = "ADMIN_PLATEFORME" | "DIRECTEUR" | "DELEGUE";
export type CurrentUser = {
  id: string;
  email: string;
  nom: string;
  telephone: string;
  role: Role;
  mfa_active: boolean;
  must_change_password: boolean;
};
export type ClassItem = {
  id: string;
  filiere_id: string;
  niveau: string;
  promotion: string;
  nom: string;
  annee_academique_id: string;
  est_active: boolean;
};
type MeResponse = {
  user: CurrentUser;
  scope: { unrestricted: boolean; institution_ids: string[]; filiere_ids: string[]; classe_ids: string[] };
};
type ClassPage = { results: ClassItem[] } | ClassItem[];
type SessionContextValue = {
  user: CurrentUser | null;
  classes: ClassItem[];
  selectedClassId: string;
  selectedClass: ClassItem | undefined;
  setSelectedClassId: (id: string) => void;
  loading: boolean;
  classesLoading: boolean;
  refreshSession: () => Promise<CurrentUser | null>;
  hasDomainAccess: boolean | null;
};

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [classSnapshot, setClassSnapshot] = useState<{ userId: string; classes: ClassItem[] } | null>(null);
  const [selectedClassId, setSelectedClassIdState] = useState("");
  const [hasDomainAccess, setHasDomainAccess] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(true);
  const classes =
    hasDomainAccess === true && user && classSnapshot?.userId === user.id
      ? classSnapshot.classes
      : [];
  const classesLoading = Boolean(user && hasDomainAccess === true && classSnapshot?.userId !== user.id);

  const refreshSession = useCallback(async () => {
    try {
      const response = await apiRequest<MeResponse>("me/");
      setUser(response.user);
      setHasDomainAccess(
        response.scope.unrestricted ||
          response.scope.institution_ids.length > 0 ||
          response.scope.filiere_ids.length > 0 ||
          response.scope.classe_ids.length > 0,
      );
      return response.user;
    } catch {
      setUser(null);
      setHasDomainAccess(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    apiRequest<MeResponse>("me/")
      .then((response) => {
        if (cancelled) return;
        setUser(response.user);
        setHasDomainAccess(
          response.scope.unrestricted ||
            response.scope.institution_ids.length > 0 ||
            response.scope.filiere_ids.length > 0 ||
            response.scope.classe_ids.length > 0,
        );
      })
      .catch(() => {
        if (cancelled) return;
        setUser(null);
        setHasDomainAccess(null);
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!user || hasDomainAccess !== true) {
      return;
    }
    let cancelled = false;
    const classPath = user.role === "ADMIN_PLATEFORME"
      ? "admin/classes/?page_size=100&est_active=true"
      : "referentiel/classes/?page_size=100";
    apiRequest<ClassPage>(classPath)
      .then((data) => {
        if (cancelled) return;
        const rows = Array.isArray(data) ? data : data.results;
        const availableRows = rows.filter((item) => item.est_active);
        setClassSnapshot({ userId: user.id, classes: availableRows });
        const saved = window.localStorage.getItem("pedago.class");
        setSelectedClassIdState(availableRows.some((item) => item.id === saved) ? saved! : availableRows[0]?.id ?? "");
      })
      .catch(() => {
        if (!cancelled) setClassSnapshot({ userId: user.id, classes: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [hasDomainAccess, user]);

  const setSelectedClassId = useCallback((id: string) => {
    setSelectedClassIdState(id);
    window.localStorage.setItem("pedago.class", id);
  }, []);
  const value: SessionContextValue = {
    user,
    classes,
    selectedClassId: classes.some((item) => item.id === selectedClassId) ? selectedClassId : (classes[0]?.id ?? ""),
    selectedClass: classes.find((item) => item.id === selectedClassId) ?? classes[0],
    setSelectedClassId,
    loading,
    classesLoading,
    refreshSession,
    hasDomainAccess,
  };
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const context = useContext(SessionContext);
  if (!context) throw new Error("useSession doit être utilisé dans SessionProvider.");
  return context;
}

export function SessionGate({ children }: { children: React.ReactNode }) {
  const { user, loading, hasDomainAccess } = useSession();
  const pathname = usePathname();
  const router = useRouter();
  const [longWait, setLongWait] = useState(false);
  useEffect(() => {
    if (!loading) return;
    const timer = window.setTimeout(() => setLongWait(true), 2500);
    return () => window.clearTimeout(timer);
  }, [loading]);
  useEffect(() => {
    if (!loading && !user) router.replace(`/auth/split/login?returnTo=${encodeURIComponent(pathname)}`);
  }, [loading, pathname, router, user]);
  useEffect(() => {
    if (!loading && user?.must_change_password && pathname !== "/auth/split/reset-password") {
      router.replace("/auth/split/reset-password?firstLogin=1");
    }
  }, [loading, pathname, router, user]);
  if (loading || !user) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background" role="status">
        <span className="h-8 w-8 animate-spin rounded-full border-2 border-primary/20 border-t-primary" />
        <span className="text-sm text-muted-foreground">
          {longWait ? "Le serveur se réveille après une période d’inactivité. Patientez quelques instants…" : "Vérification de la session…"}
        </span>
      </div>
    );
  }
  if (user.must_change_password && pathname !== "/auth/split/reset-password") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background" role="status">
        <span className="h-8 w-8 animate-spin rounded-full border-2 border-primary/20 border-t-primary" />
        <span className="sr-only">Redirection vers le changement de mot de passe…</span>
      </div>
    );
  }
  if (hasDomainAccess === false) return <NoActiveAssignment />;
  if (hasDomainAccess === null) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background" role="status">
        <span className="h-8 w-8 animate-spin rounded-full border-2 border-primary/20 border-t-primary" />
        <span className="sr-only">Vérification du périmètre…</span>
      </div>
    );
  }
  return children;
}

function NoActiveAssignment() {
  const { user, refreshSession } = useSession();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function signOut() {
    setBusy(true);
    setError("");
    try {
      await apiRequest("auth/logout/", { method: "POST", body: JSON.stringify({}) });
      await refreshSession();
      router.replace("/auth/split/login");
      router.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "La déconnexion a échoué.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-background p-5">
      <section className="w-full max-w-lg rounded-xl border border-border bg-card p-6 shadow-card">
        <p className="text-xs font-semibold uppercase tracking-wide text-warning">Accès en attente</p>
        <h1 className="mt-2 text-xl font-semibold">Aucune affectation active</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          Le compte {user?.email ? <strong>{user.email}</strong> : "connecté"} n’est lié à aucune classe,
          filière ou institution active. Demandez à l’administrateur de vérifier votre affectation; les
          permissions ne peuvent pas être activées par cette page.
        </p>
        {error && <p className="mt-3 text-sm text-destructive" role="alert">{error}</p>}
        <button
          type="button"
          disabled={busy}
          onClick={() => void signOut()}
          className="mt-5 inline-flex h-9 items-center justify-center rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary-600 disabled:opacity-60"
        >
          {busy ? "Déconnexion…" : "Se déconnecter"}
        </button>
      </section>
    </main>
  );
}
