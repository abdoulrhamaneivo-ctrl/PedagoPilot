"use client";

import { useSession } from "@/components/pedago/session-context";
import { OPEN_START_GUIDE_EVENT } from "@/components/pedago/first-connection-guide";
import { ApiError, apiRequest, messageForError } from "@/lib/api-client";
import { cn, getInitials } from "@/lib/utils";
import { ChevronDown, CircleHelp, Lock, LogOut, Settings, ShieldCheck, User } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

const menuItems = [
  { label: "Mon profil", href: "/pages/user/profile", icon: User },
  { label: "Paramètres du compte", href: "/pages/user/settings", icon: Settings },
  { label: "Verrouiller l’écran", href: "/auth/simple/lock-screen", icon: Lock },
];

const roleNames: Record<string, string> = {
  ADMIN_PLATEFORME: "Administrateur plateforme",
  DIRECTEUR: "Directeur",
  DELEGUE: "Délégué de classe",
};

export function UserMenu() {
  const { user } = useSession();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const name = user?.nom || user?.email || "Compte utilisateur";
  const role = user ? roleNames[user.role] ?? user.role : "Compte connecté";

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const itemClass =
    "flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-foreground transition-colors hover:bg-muted focus-visible:bg-muted focus-visible:outline-none";

  async function signOut() {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await apiRequest<{ detail: string }>("auth/logout/", {
        method: "POST",
        body: JSON.stringify({}),
      });
      router.replace("/auth/split/login");
      router.refresh();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        router.replace("/auth/split/login");
        router.refresh();
      } else {
        toast.error(messageForError(error));
      }
    } finally {
      setLoggingOut(false);
      setOpen(false);
    }
  }

  return (
    <div ref={rootRef} className="relative ml-1">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen(!open)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Ouvrir le menu utilisateur"
        className="flex h-9 items-center gap-2 rounded-xl border border-border/80 bg-background px-1 shadow-card transition-colors hover:border-primary/30 hover:bg-primary/5 sm:px-2.5"
      >
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-primary to-teal-500 text-2xs font-bold text-white">
          {getInitials(name)}
        </span>
        <span className="hidden text-left md:block">
          <span className="block max-w-40 truncate text-xs font-semibold leading-none">{name}</span>
          <span className="mt-0.5 flex items-center gap-1 text-2xs text-muted-foreground">
            <ShieldCheck className="h-3 w-3 text-success" />
            {role}
          </span>
        </span>
        <ChevronDown
          className={cn(
            "hidden h-3.5 w-3.5 text-muted-foreground transition-transform duration-200 sm:block",
            open && "rotate-180",
          )}
        />
      </button>

      {open && (
        <div
          role="menu"
          aria-label="Menu utilisateur"
          className="absolute right-0 top-full z-50 mt-2 w-64 rounded-xl border border-border bg-card p-1.5 shadow-dropdown"
        >
          <div className="border-b border-border px-2.5 pb-2.5 pt-1.5">
            <p className="truncate text-sm font-semibold">{name}</p>
            <p className="truncate text-xs text-muted-foreground">{user?.email}</p>
            <p className="mt-1 text-2xs text-muted-foreground">{role}</p>
          </div>
          <div className="py-1">
            {menuItems.map(({ label, href, icon: Icon }) => (
              <Link
                key={href}
                href={href}
                role="menuitem"
                onClick={() => setOpen(false)}
                className={itemClass}
              >
                <Icon className="h-4 w-4 text-muted-foreground" />
                {label}
              </Link>
            ))}
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                // Keep the guide reusable after its first automatic display on this browser.
                window.dispatchEvent(new Event(OPEN_START_GUIDE_EVENT));
                setOpen(false);
              }}
              className={itemClass}
            >
              <CircleHelp className="h-4 w-4 text-muted-foreground" />
              Revoir le guide de démarrage
            </button>
          </div>
          <div className="border-t border-border pt-1">
            <button
              type="button"
              role="menuitem"
              onClick={() => void signOut()}
              disabled={loggingOut}
              className={cn(itemClass, "text-destructive hover:bg-destructive/10")}
            >
              <LogOut className="h-4 w-4" />
              {loggingOut ? "Déconnexion…" : "Se déconnecter"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
