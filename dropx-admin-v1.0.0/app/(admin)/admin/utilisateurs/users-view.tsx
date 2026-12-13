"use client";

import { useState, type FormEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { PageHeader } from "@/components/layout/page-header";
import { apiRequest, messageForError } from "@/lib/api-client";
import { useApiResource } from "@/lib/use-api-resource";
import type { Page } from "@/lib/pedago-types";
import Link from "next/link";
import { buttonVariants } from "@/components/ui/button";
import { Check, Copy, History, KeyRound, RefreshCw, UserPlus, Users } from "lucide-react";

type User = { id: string; email: string; nom: string; telephone: string; role: string; est_actif: boolean; mfa_active: boolean; must_change_password: boolean };
type Assignment = { id: string; utilisateur_id: string; role: string; classe_id: string | null; filiere_id: string | null; institution_id: string | null; date_debut: string; date_fin: string | null };
type CreateUserResponse = { utilisateur: User };
type PasswordResetResponse = { detail: string; mot_de_passe_provisoire: string; changement_requis: boolean };
type Ref = { id: string; nom: string; promotion?: string; institution_id?: string };
type PageData<T> = Page<T>;
const roleName: Record<string, string> = { ADMIN_PLATEFORME: "Administrateur plateforme", DIRECTEUR: "Directeur", DELEGUE: "Délégué" };
const today = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Abidjan", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());

export function UsersAdminView() {
  const users = useApiResource<PageData<User>>("admin/utilisateurs/?page_size=100");
  const assignments = useApiResource<PageData<Assignment>>("admin/affectations/?page_size=100");
  const classes = useApiResource<PageData<Ref>>("admin/classes/?page_size=100");
  const filieres = useApiResource<PageData<Ref>>("admin/filieres/?page_size=100");
  const institutions = useApiResource<PageData<Ref>>("admin/institutions/?page_size=100");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [userRole, setUserRole] = useState("DIRECTEUR");
  const [assignmentRole, setAssignmentRole] = useState("DIRECTEUR");
  const [accountId, setAccountId] = useState("");
  const [scopeType, setScopeType] = useState("institution_id");
  const [scopeId, setScopeId] = useState("");
  const [startDate, setStartDate] = useState(today());
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [temporaryPassword, setTemporaryPassword] = useState<{ name: string; password: string } | null>(null);
  const [copiedPassword, setCopiedPassword] = useState(false);
  const accountRows = users.data?.results ?? [];
  const assignmentRows = assignments.data?.results ?? [];
  const selectedScopeRows = scopeType === "classe_id" ? classes.data?.results ?? [] : scopeType === "filiere_id" ? filieres.data?.results ?? [] : institutions.data?.results ?? [];

  async function createAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy("user"); setError(""); setNotice("");
    try {
      const createdName = name;
      const createdPassword = password;
      await apiRequest<CreateUserResponse>("admin/utilisateurs/", { method: "POST", body: JSON.stringify({ nom: name, email, telephone: phone, role: userRole, password }) });
      setName(""); setEmail(""); setPhone("");
      setPassword("");
      setTemporaryPassword({ name: createdName, password: createdPassword });
      setCopiedPassword(false);
      setNotice(`Compte créé pour ${email}. Aucun courriel n’a été envoyé. Le mot de passe provisoire est affiché ci-dessous pour le remettre par un canal sûr; son changement sera exigé à la première connexion. Attribuez maintenant son périmètre.`);
      users.reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function createAssignment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy("assignment"); setError(""); setNotice("");
    try {
      const payload: Record<string, string> = { utilisateur_id: accountId, role: assignmentRole, date_debut: startDate };
      if (assignmentRole !== "ADMIN_PLATEFORME") payload[scopeType] = scopeId;
      await apiRequest("admin/affectations/", { method: "POST", body: JSON.stringify(payload) });
      setNotice("L’affectation est active à partir de la date indiquée."); assignments.reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function endAssignment(id: string) {
    setBusy(id); setError(""); setNotice("");
    try { await apiRequest(`admin/affectations/${id}/end/`, { method: "POST", body: JSON.stringify({ date_fin: today() }) }); setNotice("L’affectation a été terminée aujourd’hui."); assignments.reload(); }
    catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function reopenAssignment(assignment: Assignment) {
    if (!window.confirm("Annuler la fin de cette affectation ? Elle redeviendra active à partir de sa date de début et l’action sera inscrite au journal d’audit.")) return;
    setBusy(assignment.id); setError(""); setNotice("");
    try {
      await apiRequest(`admin/affectations/${assignment.id}/reopen/`, { method: "POST" });
      setNotice("La fin de l’affectation a été annulée. L’opération est tracée dans le journal d’audit.");
      assignments.reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function deactivate(id: string) {
    if (!window.confirm("Désactiver ce compte ? Son historique sera conservé.")) return;
    setBusy(id); setError(""); setNotice("");
    try { await apiRequest(`admin/utilisateurs/${id}/`, { method: "DELETE" }); setNotice("Le compte a été désactivé. Son historique reste conservé."); users.reload(); }
    catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function reactivate(id: string) {
    if (!window.confirm("Réactiver ce compte ? Son ancienne affectation ne sera pas restaurée automatiquement.")) return;
    setBusy(id); setError(""); setNotice("");
    try {
      await apiRequest(`admin/utilisateurs/${id}/reactivate/`, { method: "POST" });
      setNotice("Compte réactivé. Attribuez de nouveau son périmètre pour lui rendre l’accès aux classes.");
      users.reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function resetPassword(user: User) {
    if (!window.confirm(`Réinitialiser le mot de passe de ${user.nom} ? Ses sessions existantes seront invalidées et un changement sera exigé à la prochaine connexion.`)) return;
    setBusy(user.id); setError(""); setNotice(""); setTemporaryPassword(null); setCopiedPassword(false);
    try {
      const response = await apiRequest<PasswordResetResponse>(`admin/utilisateurs/${user.id}/reset-password/`, { method: "POST" });
      setTemporaryPassword({ name: user.nom, password: response.mot_de_passe_provisoire });
      setNotice(response.detail);
      users.reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  async function copyTemporaryPassword() {
    if (!temporaryPassword) return;
    try {
      await navigator.clipboard.writeText(temporaryPassword.password);
      setCopiedPassword(true);
    } catch {
      setError("La copie automatique a échoué. Sélectionnez et copiez le mot de passe affiché.");
    }
  }

  return <>
    <PageHeader title="Comptes et affectations" description="Créez les accès puis reliez chaque personne à son établissement, sa filière ou sa classe." actions={<div className="flex flex-wrap gap-2"><Link href="/admin/rattrapages" className={buttonVariants({ size: "sm", variant: "outline" })}><History className="h-3.5 w-3.5" />Semaines précédentes</Link><Button size="sm" variant="outline" onClick={() => { users.reload(); assignments.reload(); }}><RefreshCw className="h-3.5 w-3.5" />Actualiser</Button></div>} />
    {(error || notice) && <p className={`mt-4 rounded-lg border p-3 text-sm ${error ? "border-destructive/25 bg-destructive/5 text-destructive" : "border-success/25 bg-success/5 text-success"}`} role={error ? "alert" : "status"}>{error || notice}</p>}
    {temporaryPassword && <Card className="mt-4 border-warning/50 bg-warning/5"><CardContent className="space-y-3 p-4"><div><p className="text-sm font-semibold">Mot de passe provisoire · {temporaryPassword.name}</p><p className="text-xs text-muted-foreground">Il ne sera plus affiché après avoir quitté cette page. Remettez-le à la personne par un canal sûr; elle devra le changer dès sa connexion.</p></div><div className="flex flex-col gap-2 sm:flex-row"><Input aria-label="Mot de passe provisoire généré" readOnly value={temporaryPassword.password} onFocus={(event) => event.currentTarget.select()} /><Button type="button" variant="outline" onClick={() => void copyTemporaryPassword()}>{copiedPassword ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}{copiedPassword ? "Copié" : "Copier"}</Button><Button type="button" variant="ghost" onClick={() => setTemporaryPassword(null)}>Masquer</Button></div></CardContent></Card>}
    <div className="mt-5 grid items-start gap-4 xl:grid-cols-2">
    <Card><CardHeader><CardTitle><UserPlus className="mr-2 inline h-4 w-4 text-primary" />Créer un compte</CardTitle><p className="mt-1 text-xs text-muted-foreground">L’adresse e-mail sert à la connexion. Le compte devra remplacer son mot de passe provisoire à la première connexion.</p></CardHeader><CardContent><form onSubmit={(event) => void createAccount(event)} className="space-y-3"><Input label="Nom complet" required value={name} onChange={(event) => setName(event.target.value)} /><Input label="Adresse e-mail" type="email" required value={email} onChange={(event) => setEmail(event.target.value)} /><Input label="Téléphone (facultatif)" type="tel" value={phone} onChange={(event) => setPhone(event.target.value)} /><Select label="Rôle du compte" value={userRole} onChange={(event) => setUserRole(event.target.value)}><option value="DIRECTEUR">Directeur</option><option value="DELEGUE">Délégué</option><option value="ADMIN_PLATEFORME">Administrateur plateforme</option></Select><Input label="Mot de passe provisoire" type="password" minLength={6} autoComplete="new-password" required value={password} onChange={(event) => setPassword(event.target.value)} hint="Le serveur contrôle la robustesse et obligera son changement lors de la première connexion." /><Button type="submit" isLoading={busy === "user"}><UserPlus className="h-4 w-4" />Créer le compte</Button></form></CardContent></Card>
      <Card><CardHeader><CardTitle>Créer une affectation</CardTitle><p className="mt-1 text-xs text-muted-foreground">La date de début doit être aujourd’hui ou antérieure. Une seule affectation active par classe est admise pour un Délégué.</p></CardHeader><CardContent><form onSubmit={(event) => void createAssignment(event)} className="space-y-3"><Select label="Compte actif" required value={accountId} onChange={(event) => { const id = event.target.value; const account = accountRows.find((item) => item.id === id); setAccountId(id); if (account) { setAssignmentRole(account.role); setScopeType(account.role === "DELEGUE" ? "classe_id" : "institution_id"); setScopeId(""); } }}><option value="">Choisir un compte</option>{accountRows.filter((item) => item.est_actif).map((item) => <option key={item.id} value={item.id}>{item.nom} · {item.email}</option>)}</Select><p className="rounded-md bg-muted/50 px-3 py-2 text-xs text-muted-foreground">Rôle : <span className="font-medium text-foreground">{roleName[assignmentRole] ?? assignmentRole}</span></p>{assignmentRole !== "ADMIN_PLATEFORME" && <><Select label="Type de périmètre" value={scopeType} onChange={(event) => { setScopeType(event.target.value); setScopeId(""); }}><option value="institution_id">Établissement</option><option value="filiere_id">Filière</option><option value="classe_id">Classe</option></Select><Select label="Périmètre" required value={scopeId} onChange={(event) => setScopeId(event.target.value)}><option value="">Choisir</option>{selectedScopeRows.map((item) => <option key={item.id} value={item.id}>{item.nom}{item.promotion ? ` · ${item.promotion}` : ""}</option>)}</Select></>}<Input label="Date de début" type="date" required value={startDate} max={today()} onChange={(event) => setStartDate(event.target.value)} /><Button type="submit" isLoading={busy === "assignment"} disabled={!accountId || (assignmentRole !== "ADMIN_PLATEFORME" && !scopeId)}>Affecter maintenant</Button></form></CardContent></Card>
    </div>
    <Card className="mt-5"><CardHeader className="flex flex-row items-center justify-between"><div><CardTitle><Users className="mr-2 inline h-4 w-4 text-primary" />Comptes</CardTitle><p className="mt-1 text-xs text-muted-foreground">{users.data?.count ?? 0} compte(s)</p></div></CardHeader><CardContent className="space-y-2">{users.loading && <p className="text-sm text-muted-foreground">Chargement des comptes…</p>}{(users.data?.results ?? []).map((item) => <div key={item.id} className="flex flex-col gap-3 rounded-lg border border-border p-3 sm:flex-row sm:items-center"><div className="min-w-0 flex-1"><p className="text-sm font-semibold">{item.nom}</p><p className="text-xs text-muted-foreground">{item.email}{item.telephone ? ` · ${item.telephone}` : ""}</p></div><Badge variant={item.est_actif ? "success" : "secondary"}>{roleName[item.role] ?? item.role} · {item.est_actif ? "Actif" : "Inactif"}</Badge>{item.est_actif && item.must_change_password && <Badge variant="warning">Mot de passe à changer</Badge>}<div className="flex flex-wrap gap-2">{item.est_actif && <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void resetPassword(item)}><KeyRound className="h-3.5 w-3.5" />Réinitialiser le mot de passe</Button>}{item.est_actif ? <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void deactivate(item.id)}>Bloquer le compte</Button> : <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void reactivate(item.id)}>Réactiver</Button>}</div></div>)}</CardContent></Card>
    <Card className="mt-5"><CardHeader><CardTitle>Affectations en cours et historiques</CardTitle><p className="mt-1 text-xs text-muted-foreground">Une affectation terminée aujourd’hui peut être rétablie. Pour une affectation terminée auparavant, créez-en une nouvelle à partir d’aujourd’hui afin de conserver l’historique.</p></CardHeader><CardContent className="space-y-2">{assignments.loading && <p className="text-sm text-muted-foreground">Chargement des affectations…</p>}{assignmentRows.map((item) => <div key={item.id} className="flex flex-col gap-3 rounded-lg border border-border p-3 sm:flex-row sm:items-center"><div className="min-w-0 flex-1"><p className="text-sm font-semibold">{accountRows.find((account) => account.id === item.utilisateur_id)?.nom ?? item.utilisateur_id} · {roleName[item.role] ?? item.role}</p><p className="text-xs text-muted-foreground">{item.classe_id ? `Classe ${classes.data?.results.find((ref) => ref.id === item.classe_id)?.nom ?? ""}` : item.filiere_id ? `Filière ${filieres.data?.results.find((ref) => ref.id === item.filiere_id)?.nom ?? ""}` : item.institution_id ? institutions.data?.results.find((ref) => ref.id === item.institution_id)?.nom ?? "Établissement" : "Périmètre plateforme"} · depuis le {item.date_debut}{item.date_fin ? ` · jusqu’au ${item.date_fin}` : ""}</p></div><Badge variant={item.date_fin ? "secondary" : "success"}>{item.date_fin ? "Terminée" : "Active"}</Badge>{!item.date_fin && <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void endAssignment(item.id)}>Terminer</Button>}{item.date_fin === today() && <Button size="sm" variant="outline" disabled={Boolean(busy)} isLoading={busy === item.id} onClick={() => void reopenAssignment(item)}>Annuler la fin</Button>}</div>)}</CardContent></Card>
  </>;
}
