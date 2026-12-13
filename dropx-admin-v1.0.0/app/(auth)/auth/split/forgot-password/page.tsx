import { AuthBrand } from "@/components/layout/auth-brand";
import { ForgotPasswordForm } from "@/components/pedago/password-forms";
import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Mot de passe oublié",
};

export default function SplitForgotPasswordPage() {
  return (
    <div className="grid w-full self-stretch lg:grid-cols-2">
      <div className="hidden lg:flex flex-col items-center justify-center bg-primary p-8 text-primary-foreground">
        <h2 className="text-3xl font-bold">Retrouvez votre accès.</h2>
        <p className="mt-2 max-w-sm text-center text-primary-foreground/80">
          Demandez un lien sécurisé envoyé à votre adresse professionnelle.
        </p>
      </div>
      <div className="flex items-center justify-center p-8">
        <div className="w-full max-w-sm space-y-6">
          <AuthBrand />
          <div>
            <h1 className="text-2xl font-bold">Mot de passe oublié</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Indiquez l’adresse e-mail associée à votre compte EMSP.
            </p>
          </div>
          <ForgotPasswordForm />
          <p className="text-sm text-muted-foreground">
            <Link href="/auth/split/login" className="text-primary hover:underline">
              Retour à la connexion
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}
