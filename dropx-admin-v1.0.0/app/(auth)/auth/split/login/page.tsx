import { AuthBrand } from "@/components/layout/auth-brand";
import { LoginForm } from "@/components/pedago/login-form";
import type { Metadata } from "next";
import { BookOpenCheck, Bot, CalendarDays, ShieldCheck } from "lucide-react";

export const metadata: Metadata = {
  title: "Connexion",
};

export default function SplitLoginPage() {
  return (
    <div className="grid w-full self-stretch lg:grid-cols-2">
      <div className="hidden lg:flex flex-col items-center justify-center bg-primary p-8 text-primary-foreground">
        <div className="w-full max-w-lg">
          <p className="text-xs font-bold uppercase tracking-[0.18em] text-primary-foreground/75">
            Espace pédagogique · EMSP
          </p>
          <h2 className="mt-5 max-w-md text-4xl font-bold leading-tight">
            Le suivi des cours, au même endroit.
          </h2>
          <p className="mt-4 max-w-md text-base leading-7 text-primary-foreground/80">
            Retrouvez le planning publié, les déclarations de séances et la progression des modules
            de vos classes dans un espace clair.
          </p>
          <ul className="mt-10 space-y-5">
            <li className="flex items-start gap-3">
              <CalendarDays className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <span>
                <strong className="block">Planning officiel</strong>
                <span className="text-sm text-primary-foreground/75">
                  Consultez les séances publiées de votre classe.
                </span>
              </span>
            </li>
            <li className="flex items-start gap-3">
              <BookOpenCheck className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <span>
                <strong className="block">Progression des modules</strong>
                <span className="text-sm text-primary-foreground/75">
                  Suivez les heures réalisées et celles qui restent.
                </span>
              </span>
            </li>
            <li className="flex items-start gap-3">
              <Bot className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <span>
                <strong className="block">Assistant pédagogique</strong>
                <span className="text-sm text-primary-foreground/75">
                  Posez vos questions à partir des données disponibles.
                </span>
              </span>
            </li>
          </ul>
          <p className="mt-10 flex items-center gap-2 text-xs text-primary-foreground/70">
            <ShieldCheck className="h-4 w-4" aria-hidden="true" />
            Accès sécurisé selon votre affectation institutionnelle
          </p>
        </div>
      </div>
      <div className="flex items-center justify-center p-8">
        <div className="w-full max-w-sm space-y-6">
          <AuthBrand />
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.16em] text-primary">
              EMSP · Abidjan
            </p>
            <h1 className="mt-2 text-2xl font-bold">Connexion à l’espace pédagogique</h1>
            <p className="mt-1 text-sm leading-6 text-muted-foreground">
              Saisissez vos identifiants professionnels pour accéder aux outils de votre rôle.
            </p>
          </div>
          <LoginForm />
        </div>
      </div>
    </div>
  );
}
