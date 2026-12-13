"use client";

import { useSession } from "@/components/pedago/session-context";
import { Button } from "@/components/ui/button";
import type { Role } from "@/components/pedago/session-context";
import {
  ArrowLeft,
  ArrowRight,
  BookOpenCheck,
  CalendarDays,
  CheckCircle2,
  FileUp,
  LayoutDashboard,
  MessageCircle,
  ShieldCheck,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

export const OPEN_START_GUIDE_EVENT = "pedago:open-start-guide";
const GUIDE_STATE_EVENT = "pedago:start-guide-state";

type GuideStep = {
  title: string;
  description: string;
  href?: string;
  action?: string;
  icon: LucideIcon;
};

const GUIDE_VERSION = "v1";

// Treat browser storage as an external store so the first-run state stays hydration-safe.
function useGuideCompleted(storageKey: string | null) {
  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      window.addEventListener("storage", onStoreChange);
      window.addEventListener(GUIDE_STATE_EVENT, onStoreChange);
      return () => {
        window.removeEventListener("storage", onStoreChange);
        window.removeEventListener(GUIDE_STATE_EVENT, onStoreChange);
      };
    },
    [],
  );
  const getSnapshot = useCallback(() => {
    if (!storageKey) return true;
    try {
      return window.localStorage.getItem(storageKey) === "done";
    } catch {
      return false;
    }
  }, [storageKey]);

  return useSyncExternalStore(subscribe, getSnapshot, () => true);
}

function getGuideSteps(role: Role): GuideStep[] {
  const welcome: GuideStep = {
    title: "Bienvenue sur PÉDAGO PILOT",
    description:
      "Ce guide présente les écrans utiles à votre rôle. Vos classes et vos droits sont chargés depuis votre compte; aucune configuration n’est à refaire sur cet appareil.",
    icon: ShieldCheck,
  };

  if (role === "ADMIN_PLATEFORME") {
    return [
      welcome,
      {
        title: "Comptes et affectations",
        description:
          "Créez les comptes, réinitialisez un mot de passe ou bloquez un accès, puis rattachez chaque personne à son périmètre.",
        href: "/admin/utilisateurs",
        action: "Ouvrir les comptes",
        icon: Users,
      },
      {
        title: "Référentiels de l’école",
        description:
          "Gérez les années, filières, classes et modules. Les éléments déjà utilisés restent dans l’historique lorsqu’ils sont archivés.",
        href: "/admin/referentiels",
        action: "Ouvrir les référentiels",
        icon: BookOpenCheck,
      },
      {
        title: "Imports de planning",
        description:
          "Déposez un PDF, vérifiez les séances extraites, rattachez les modules puis confirmez la programmation après la revue.",
        href: "/app/imports",
        action: "Ouvrir les imports",
        icon: FileUp,
      },
      {
        title: "Semaines précédentes",
        description:
          "Pour une classe qui rejoint la plateforme en cours d’année, importez les anciens plannings puis saisissez le résultat des séances jour par jour.",
        href: "/admin/rattrapages",
        action: "Ouvrir les semaines précédentes",
        icon: CalendarDays,
      },
    ];
  }

  if (role === "DIRECTEUR") {
    return [
      welcome,
      {
        title: "Votre tableau de bord",
        description:
          "Retrouvez les heures réalisées, les séances en attente et les modules à surveiller pour la classe active.",
        href: "/dashboard",
        action: "Ouvrir le tableau de bord",
        icon: LayoutDashboard,
      },
      {
        title: "Changer de classe",
        description:
          "Si plusieurs classes vous sont affectées, choisissez-en une dans le sélecteur en haut de l’écran. Le planning, les modules et les indicateurs suivent cette sélection.",
        icon: Users,
      },
      {
        title: "Calendrier et planning",
        description:
          "Ouvrez une date du calendrier pour consulter les séances. Le planning officiel permet aussi de vérifier ou d’importer une programmation.",
        href: "/app/calendar",
        action: "Ouvrir le calendrier",
        icon: CalendarDays,
      },
      {
        title: "Importer et publier un planning",
        description:
          "Après l’analyse du PDF, relisez les séances, corrigez les professeurs et modules extraits, puis confirmez pour publier la version officielle.",
        href: "/app/imports",
        action: "Ouvrir les imports",
        icon: FileUp,
      },
      {
        title: "Progression et assistant",
        description:
          "Consultez les heures et l’historique des cours dans Modules. Dans l’assistant, posez vos questions avec vos mots sur la classe sélectionnée.",
        href: "/app/modules",
        action: "Ouvrir les modules",
        icon: MessageCircle,
      },
    ];
  }

  return [
    welcome,
    {
      title: "Votre classe et le calendrier",
      description:
        "Le calendrier affiche les séances prévues par le planning officiel. Touchez une date pour vérifier les cours de la journée.",
      href: "/app/calendar",
      action: "Ouvrir le calendrier",
      icon: CalendarDays,
    },
    {
      title: "Déclarer les cours du jour",
      description:
        "Dans Déclarations, indiquez pour chaque séance si le cours a eu lieu, a été annulé, reporté ou partiellement effectué. Un motif est demandé selon le résultat.",
      href: "/app/declarations",
      action: "Ouvrir les déclarations",
      icon: CheckCircle2,
    },
    {
      title: "Retrouver vos déclarations",
      description:
        "L’historique rassemble les déclarations déjà signées afin d’éviter de les saisir une seconde fois.",
      href: "/app/historique",
      action: "Ouvrir l’historique",
      icon: CalendarDays,
    },
    {
      title: "Modules et assistant pédagogique",
      description:
        "Consultez les heures réalisées et restantes dans Modules. Vous pouvez aussi poser librement vos questions dans l’assistant au sujet de votre classe.",
      href: "/app/modules",
      action: "Ouvrir les modules",
      icon: MessageCircle,
    },
  ];
}

export function FirstConnectionGuide() {
  const { user, hasDomainAccess } = useSession();
  const [replayOpen, setReplayOpen] = useState(false);
  const [dismissedUserId, setDismissedUserId] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ userId: string | null; index: number }>({
    userId: null,
    index: 0,
  });
  const dialogRef = useRef<HTMLElement>(null);
  const steps = useMemo(() => (user ? getGuideSteps(user.role) : []), [user]);
  const storageKey = user ? `pedago:start-guide:${GUIDE_VERSION}:${user.id}` : null;
  const completed = useGuideCompleted(storageKey);
  const stepIndex = progress.userId === (user?.id ?? null) ? progress.index : 0;
  const safeStepIndex = Math.min(stepIndex, Math.max(steps.length - 1, 0));
  const currentStep = steps[safeStepIndex];
  const open =
    hasDomainAccess === true &&
    !!user &&
    (replayOpen || (!completed && dismissedUserId !== user.id));

  const goToStep = (index: number) => {
    setProgress({ userId: user?.id ?? null, index });
  };

  const finishGuide = useCallback(() => {
    if (storageKey) {
      // Persist completion per account and browser; a new browser/device will have a fresh key.
      try {
        window.localStorage.setItem(storageKey, "done");
      } catch {
        // Dismissing the guide must still work when browser storage is unavailable.
      }
      window.dispatchEvent(new Event(GUIDE_STATE_EVENT));
    }
    if (user) setDismissedUserId(user.id);
    setReplayOpen(false);
  }, [storageKey, user]);

  useEffect(() => {
    const reopenGuide = () => {
      setProgress({ userId: null, index: 0 });
      setReplayOpen(true);
    };
    window.addEventListener(OPEN_START_GUIDE_EVENT, reopenGuide);
    return () => window.removeEventListener(OPEN_START_GUIDE_EVENT, reopenGuide);
  }, []);

  useEffect(() => {
    if (!open) return;
    dialogRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        finishGuide();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) return;
      const controls = dialogRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href]',
      );
      if (controls.length === 0) return;
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [finishGuide, open, safeStepIndex]);

  function continueGuide() {
    if (safeStepIndex >= steps.length - 1) {
      finishGuide();
      return;
    }
    goToStep(safeStepIndex + 1);
  }

  if (!open || !currentStep || !user) return null;
  const Icon = currentStep.icon;

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]">
      <section
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="start-guide-title"
        aria-describedby="start-guide-description"
        tabIndex={-1}
        className="w-full max-w-lg rounded-2xl border border-border bg-card shadow-modal"
      >
        <div className="flex items-start gap-4 p-5 sm:p-6">
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <Icon className="h-5 w-5" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-primary">
                Guide de démarrage · {safeStepIndex + 1}/{steps.length}
              </p>
              <button
                type="button"
                onClick={finishGuide}
                className="rounded-md p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                aria-label="Fermer le guide"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <h2 id="start-guide-title" className="mt-2 text-lg font-semibold text-foreground">
              {currentStep.title}
            </h2>
          </div>
        </div>

        <div className="px-5 pb-5 sm:px-6 sm:pb-6">
          <div className="mb-4 flex gap-1.5" aria-hidden="true">
            {steps.map((step, index) => (
              <span
                key={step.title}
                className={`h-1 flex-1 rounded-full ${index <= safeStepIndex ? "bg-primary" : "bg-muted"}`}
              />
            ))}
          </div>
          <p id="start-guide-description" className="text-sm leading-6 text-muted-foreground">
            {currentStep.description}
          </p>

          <div className="mt-6 flex flex-col-reverse gap-2 border-t border-border pt-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2">
              {safeStepIndex > 0 ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => goToStep(safeStepIndex - 1)}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  Précédent
                </Button>
              ) : (
                <Button variant="ghost" size="sm" onClick={finishGuide}>
                  Passer le guide
                </Button>
              )}
            </div>
            <div className="flex flex-col-reverse gap-2 sm:flex-row">
              {currentStep.href && currentStep.action && (
                <Link
                  href={currentStep.href}
                  onClick={finishGuide}
                  className="inline-flex h-8 items-center justify-center rounded-lg border border-border px-3 text-xs font-medium transition-colors hover:bg-accent"
                >
                  {currentStep.action}
                </Link>
              )}
              <Button size="sm" onClick={continueGuide}>
                {safeStepIndex === steps.length - 1 ? "Terminer" : "Suivant"}
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
