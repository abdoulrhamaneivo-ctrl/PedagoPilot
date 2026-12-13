import { AuthBrand } from "@/components/layout/auth-brand";
import { ResetPasswordForm } from "@/components/pedago/password-forms";
import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Définir un mot de passe",
};

export default function SplitResetPasswordPage() {
  return (
    <div className="grid w-full self-stretch lg:grid-cols-2">
      <div className="hidden lg:flex flex-col items-center justify-center bg-primary p-8 text-primary-foreground">
        <h2 className="text-3xl font-bold">Sécurisez votre compte EMSP.</h2>
        <p className="mt-2 max-w-sm text-center text-primary-foreground/80">
          Un mot de passe personnel protège vos données et votre espace pédagogique.
        </p>
      </div>
      <div className="flex items-center justify-center p-8">
        <div className="w-full max-w-sm space-y-6">
          <AuthBrand />
          <div>
            <h1 className="text-2xl font-bold">Définir un mot de passe</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Si vous venez de vous connecter pour la première fois, remplacez votre mot de passe provisoire.
            </p>
          </div>
          <ResetPasswordForm />
        </div>
      </div>
    </div>
  );
}
