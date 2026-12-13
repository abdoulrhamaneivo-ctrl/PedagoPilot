"use client";

import { useState, type FormEvent } from "react";
import { Archive, Building2, CalendarDays, Check, GraduationCap, Pencil, Plus, RefreshCw, School, Users, X } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { apiRequest, messageForError } from "@/lib/api-client";
import { useApiResource } from "@/lib/use-api-resource";

type Institution = { id: string; nom: string; code: string };
type Filiere = { id: string; institution_id: string; nom: string; code_faculte: string };
type Year = { id: string; libelle: string; date_debut: string; date_fin: string | null; est_courante: boolean };
type ClassItem = { id: string; filiere_id: string; annee_academique_id: string; niveau: string; nom: string; promotion: string; est_active: boolean };
type Calendar = { id: string; classe_id: string; semestre: number; date_debut: string; date_fin: string | null; jours_feries: string[]; jours_sans_cours: string[] };
type Teacher = { id: string; titre: string; nom_complet: string; statut: string };
type PageData<T> = { count: number; results: T[] };
const today = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Abidjan", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
const csvDates = (value: string) => value.split(/[\n,;]+/).map((item) => item.trim()).filter(Boolean);

export function ReferentialsView() {
  const institutions = useApiResource<PageData<Institution>>("admin/institutions/?page_size=100");
  const filieres = useApiResource<PageData<Filiere>>("admin/filieres/?page_size=100");
  const years = useApiResource<PageData<Year>>("admin/annees-academiques/?page_size=100");
  const classes = useApiResource<PageData<ClassItem>>("admin/classes/?page_size=100");
  const calendars = useApiResource<PageData<Calendar>>("admin/calendrier/?page_size=100");
  const teachers = useApiResource<PageData<Teacher>>("admin/enseignants/?page_size=100");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [institutionName, setInstitutionName] = useState("");
  const [filiereName, setFiliereName] = useState("");
  const [institutionId, setInstitutionId] = useState("");
  const [yearLabel, setYearLabel] = useState("");
  const [yearStart, setYearStart] = useState(today());
  const [className, setClassName] = useState("");
  const [classLevel, setClassLevel] = useState("L3");
  const [promotion, setPromotion] = useState("");
  const [filiereId, setFiliereId] = useState("");
  const [yearId, setYearId] = useState("");
  const [calendarClass, setCalendarClass] = useState("");
  const [calendarSemester, setCalendarSemester] = useState("1");
  const [calendarStart, setCalendarStart] = useState(today());
  const [holidays, setHolidays] = useState("");
  const [noClassDays, setNoClassDays] = useState("");
  const [editingCalendarId, setEditingCalendarId] = useState("");
  const [teacherTitle, setTeacherTitle] = useState("");
  const [teacherName, setTeacherName] = useState("");
  const institutionRows = institutions.data?.results ?? [];
  const filiereRows = filieres.data?.results ?? [];
  const yearRows = years.data?.results ?? [];
  const classRows = classes.data?.results ?? [];
  const calendarRows = calendars.data?.results ?? [];
  const teacherRows = teachers.data?.results ?? [];

  async function submit(event: FormEvent<HTMLFormElement>, id: string, path: string, payload: Record<string, unknown>, clear: () => void, refresh: () => void) {
    event.preventDefault(); setBusy(id); setError(""); setNotice("");
    try { await apiRequest(path, { method: "POST", body: JSON.stringify(payload) }); clear(); refresh(); setNotice("La référence a été enregistrée."); }
    catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }
  async function activate(item: ClassItem) {
    setBusy(item.id); setError(""); setNotice("");
    try { await apiRequest(`admin/classes/${item.id}/activation/`, { method: "POST", body: JSON.stringify({ est_active: !item.est_active, active_depuis: !item.est_active ? today() : null }) }); classes.reload(); setNotice(item.est_active ? "La classe a été désactivée." : "La classe est active et peut recevoir des affectations."); }
    catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }
  async function closeCalendar(item: Calendar) {
    setBusy(item.id); setError(""); setNotice("");
    try { await apiRequest(`admin/calendrier/${item.id}/cloture/`, { method: "POST", body: JSON.stringify({}) }); calendars.reload(); setNotice("Le semestre a été clôturé manuellement."); }
    catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }
  function editCalendar(item: Calendar) {
    setError(""); setNotice("");
    setEditingCalendarId(item.id);
    setCalendarClass(item.classe_id);
    setCalendarSemester(String(item.semestre));
    setCalendarStart(item.date_debut);
    setHolidays(item.jours_feries.join(", "));
    setNoClassDays(item.jours_sans_cours.join(", "));
    window.requestAnimationFrame(() =>
      document.getElementById("semester-calendar-form")?.scrollIntoView({ behavior: "smooth", block: "center" }),
    );
  }
  function cancelCalendarEdit() {
    setEditingCalendarId("");
    setCalendarClass(""); setCalendarSemester("1"); setCalendarStart(today());
    setHolidays(""); setNoClassDays("");
  }
  async function saveCalendar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy("calendar"); setError(""); setNotice("");
    const payload = {
      classe_id: calendarClass,
      semestre: Number(calendarSemester),
      date_debut: calendarStart,
      jours_feries: csvDates(holidays),
      jours_sans_cours: csvDates(noClassDays),
    };
    try {
      if (editingCalendarId) {
        await apiRequest(`admin/calendrier/${editingCalendarId}/`, { method: "PATCH", body: JSON.stringify(payload) });
        setNotice("Le calendrier a été mis à jour. Les dates retirées de « sans cours » pourront maintenant recevoir une programmation.");
      } else {
        await apiRequest("admin/calendrier/", { method: "POST", body: JSON.stringify(payload) });
        setNotice("Le calendrier a été créé.");
      }
      cancelCalendarEdit(); calendars.reload();
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }
  function refreshAll() { [institutions, filieres, years, classes, calendars, teachers].forEach((item) => item.reload()); }

  async function renameReference(path: string, nomField: string, value: string) {
    setBusy(path); setError(""); setNotice("");
    try {
      await apiRequest(path, { method: "PATCH", body: JSON.stringify({ [nomField]: value.trim() }) });
      refreshAll(); setNotice("Le nom a été modifié et le changement est tracé."); return true;
    } catch (cause) { setError(messageForError(cause)); return false; }
    finally { setBusy(""); }
  }

  async function archiveReference(entity: string, id: string) {
    if (!window.confirm("Archiver cette référence ? Elle ne sera plus proposée pour les nouveaux choix et son historique sera conservé.")) return;
    setBusy(id); setError(""); setNotice("");
    try {
      await apiRequest(`admin/referentiels/${entity}/${id}/archive/`, { method: "PATCH", body: JSON.stringify({ est_archive: true }) });
      refreshAll(); setNotice("La référence a été archivée. Son historique est conservé.");
    } catch (cause) { setError(messageForError(cause)); }
    finally { setBusy(""); }
  }

  return <>
    <PageHeader title="Référentiels pédagogiques" description="Structurez l’EMSP, ses filières et classes, les années académiques, calendriers et enseignants." actions={<Button size="sm" variant="outline" onClick={refreshAll}><RefreshCw className="h-3.5 w-3.5" />Actualiser</Button>} />
    {(error || notice) && <p role={error ? "alert" : "status"} className={`mt-4 rounded-lg border p-3 text-sm ${error ? "border-destructive/25 bg-destructive/5 text-destructive" : "border-success/25 bg-success/5 text-success"}`}>{error || notice}</p>}
    <div className="mt-5 grid gap-4 xl:grid-cols-2">
      <Card><CardHeader><CardTitle><Building2 className="mr-2 inline h-4 w-4 text-primary" />Établissements</CardTitle></CardHeader><CardContent><form className="flex flex-col gap-2 sm:flex-row sm:items-end" onSubmit={(event) => void submit(event, "institution", "admin/institutions/", { nom: institutionName, code: "", aliases: [] }, () => setInstitutionName(""), institutions.reload)}><Input label="Nom" required value={institutionName} onChange={(event) => setInstitutionName(event.target.value)} /><Button type="submit" size="sm" isLoading={busy === "institution"}><Plus className="h-4 w-4" />Ajouter</Button></form><div className="mt-4 space-y-2">{institutionRows.map((item) => <Row key={item.id} name={item.nom} detail={item.code || "Établissement"} busy={busy === item.id} onRename={(value) => renameReference(`admin/institutions/${item.id}/`, "nom", value)} onArchive={() => archiveReference("institutions", item.id)} />)}{institutionRows.length === 0 && <Empty label="Aucun établissement enregistré." />}</div></CardContent></Card>
      <Card><CardHeader><CardTitle><GraduationCap className="mr-2 inline h-4 w-4 text-primary" />Filières</CardTitle></CardHeader><CardContent><form className="space-y-2" onSubmit={(event) => void submit(event, "filiere", "admin/filieres/", { institution_id: institutionId, nom: filiereName, code_faculte: "" }, () => setFiliereName(""), filieres.reload)}><Select label="Établissement" required value={institutionId} onChange={(event) => setInstitutionId(event.target.value)}><option value="">Choisir…</option>{institutionRows.map((item) => <option key={item.id} value={item.id}>{item.nom}</option>)}</Select><div className="flex items-end gap-2"><Input label="Nom de la filière" required value={filiereName} onChange={(event) => setFiliereName(event.target.value)} /><Button type="submit" size="sm" isLoading={busy === "filiere"} disabled={!institutionId}><Plus className="h-4 w-4" />Ajouter</Button></div></form><div className="mt-4 space-y-2">{filiereRows.map((item) => <Row key={item.id} name={item.nom} detail={institutionRows.find((row) => row.id === item.institution_id)?.nom ?? "Établissement"} busy={busy === item.id} onRename={(value) => renameReference(`admin/filieres/${item.id}/`, "nom", value)} onArchive={() => archiveReference("filieres", item.id)} />)}{filiereRows.length === 0 && <Empty label="Aucune filière enregistrée." />}</div></CardContent></Card>
      <Card><CardHeader><CardTitle><CalendarDays className="mr-2 inline h-4 w-4 text-primary" />Années académiques</CardTitle><p className="mt-1 text-xs text-muted-foreground">La date de fin reste vide jusqu’à la clôture manuelle.</p></CardHeader><CardContent><form className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end" onSubmit={(event) => void submit(event, "year", "admin/annees-academiques/", { libelle: yearLabel, date_debut: yearStart, est_courante: true }, () => setYearLabel(""), years.reload)}><Input label="Libellé" required value={yearLabel} onChange={(event) => setYearLabel(event.target.value)} placeholder="2026-2027" /><Input label="Date de début" type="date" required value={yearStart} onChange={(event) => setYearStart(event.target.value)} /><Button type="submit" size="sm" isLoading={busy === "year"}><Plus className="h-4 w-4" />Créer</Button></form><div className="mt-4 space-y-2">{yearRows.map((item) => <Row key={item.id} name={item.libelle} detail={`${item.date_debut}${item.date_fin ? ` – ${item.date_fin}` : " · fin manuelle"}`} badge={item.est_courante ? "Année courante" : undefined} busy={busy === item.id} onRename={(value) => renameReference(`admin/annees-academiques/${item.id}/`, "libelle", value)} onArchive={() => archiveReference("annees-academiques", item.id)} />)}{yearRows.length === 0 && <Empty label="Aucune année académique enregistrée." />}</div></CardContent></Card>
      <Card><CardHeader><CardTitle><School className="mr-2 inline h-4 w-4 text-primary" />Classes</CardTitle><p className="mt-1 text-xs text-muted-foreground">Une classe nouvellement créée doit être activée avant d’être affectée.</p></CardHeader><CardContent><form className="space-y-2" onSubmit={(event) => void submit(event, "class", "admin/classes/", { filiere_id: filiereId, niveau: classLevel, promotion, nom: className, annee_academique_id: yearId, aliases: [] }, () => setClassName(""), classes.reload)}><div className="grid gap-2 sm:grid-cols-2"><Select label="Filière" required value={filiereId} onChange={(event) => setFiliereId(event.target.value)}><option value="">Choisir…</option>{filiereRows.map((item) => <option key={item.id} value={item.id}>{item.nom}</option>)}</Select><Select label="Année académique" required value={yearId} onChange={(event) => setYearId(event.target.value)}><option value="">Choisir…</option>{yearRows.map((item) => <option key={item.id} value={item.id}>{item.libelle}</option>)}</Select><Select label="Niveau" value={classLevel} onChange={(event) => setClassLevel(event.target.value)}>{["L1", "L2", "L3", "M1", "M2"].map((item) => <option key={item}>{item}</option>)}</Select><Input label="Promotion" required value={promotion} onChange={(event) => setPromotion(event.target.value)} placeholder="PROMO 3" /></div><div className="flex items-end gap-2"><Input label="Nom de la classe" required value={className} onChange={(event) => setClassName(event.target.value)} /><Button type="submit" size="sm" isLoading={busy === "class"} disabled={!filiereId || !yearId}><Plus className="h-4 w-4" />Créer</Button></div></form><div className="mt-4 space-y-2">{classRows.map((item) => <Row key={item.id} name={item.nom} detail={`${filiereRows.find((row) => row.id === item.filiere_id)?.nom ?? "Filière"} · ${yearRows.find((row) => row.id === item.annee_academique_id)?.libelle ?? "Année"} · ${item.promotion}`} badge={item.est_active ? "Active" : "Inactive"} busy={busy === item.id} onRename={(value) => renameReference(`admin/classes/${item.id}/`, "nom", value)} onArchive={() => archiveReference("classes", item.id)} action={<Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void activate(item)}>{item.est_active ? "Désactiver" : "Activer"}</Button>} />)}{classRows.length === 0 && <Empty label="Aucune classe enregistrée." />}</div></CardContent></Card>
      <Card>
        <CardHeader>
          <CardTitle><CalendarDays className="mr-2 inline h-4 w-4 text-primary" />Calendriers de semestre</CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">Le début est défini ici; la fin se fait par action explicite. Un calendrier actif peut être corrigé si un planning change.</p>
        </CardHeader>
        <CardContent>
          {/* Editing the calendar lets an administrator remove an outdated no-class date before reanalysis. */}
          <form id="semester-calendar-form" className="space-y-2" onSubmit={(event) => void saveCalendar(event)}>
            <div className="grid gap-2 sm:grid-cols-3">
              <Select label="Classe" required value={calendarClass} onChange={(event) => setCalendarClass(event.target.value)}>
                <option value="">Choisir…</option>{classRows.map((item) => <option key={item.id} value={item.id}>{item.nom}</option>)}
              </Select>
              <Select label="Semestre" value={calendarSemester} onChange={(event) => setCalendarSemester(event.target.value)}>
                {Array.from({ length: 10 }, (_, index) => <option key={index + 1}>{index + 1}</option>)}
              </Select>
              <Input label="Début du semestre" type="date" required value={calendarStart} onChange={(event) => setCalendarStart(event.target.value)} />
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              <Input label="Jours fériés (dates séparées par virgule)" value={holidays} onChange={(event) => setHolidays(event.target.value)} placeholder="2026-12-25, 2027-01-01" />
              <div>
                <Input label="Dates sans cours (séparées par virgule)" value={noClassDays} onChange={(event) => setNoClassDays(event.target.value)} placeholder="2026-12-11, 2026-12-25" />
                <p className="mt-1 text-xs text-muted-foreground">Ce sont des dates précises. Pour autoriser le cours du vendredi, modifiez le calendrier et retirez la date du vendredi de cette liste.</p>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="submit" size="sm" isLoading={busy === "calendar"} disabled={!calendarClass}>
                {editingCalendarId ? <Check className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
                {editingCalendarId ? "Enregistrer les changements" : "Créer le calendrier"}
              </Button>
              {editingCalendarId && <Button type="button" size="sm" variant="outline" disabled={Boolean(busy)} onClick={cancelCalendarEdit}>Annuler la modification</Button>}
            </div>
          </form>
          <div className="mt-4 space-y-2">
            {calendarRows.map((item) => (
              <Row
                key={item.id}
                name={`${classRows.find((row) => row.id === item.classe_id)?.nom ?? "Classe"} · semestre ${item.semestre}`}
                detail={`${item.date_debut}${item.date_fin ? ` – clôturé le ${item.date_fin}` : " · en cours"} · ${item.jours_sans_cours.length} date(s) sans cours`}
                busy={busy === item.id}
                onArchive={() => archiveReference("calendriers", item.id)}
                action={!item.date_fin ? <>
                  <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => editCalendar(item)}><Pencil className="h-3.5 w-3.5" />Modifier</Button>
                  <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void closeCalendar(item)}>Clôturer</Button>
                </> : undefined}
              />
            ))}
            {calendarRows.length === 0 && <Empty label="Aucun calendrier de semestre enregistré." />}
          </div>
        </CardContent>
      </Card>
      <Card><CardHeader><CardTitle><Users className="mr-2 inline h-4 w-4 text-primary" />Répertoire des enseignants</CardTitle></CardHeader><CardContent><form className="grid gap-2 sm:grid-cols-[120px_1fr_auto] sm:items-end" onSubmit={(event) => void submit(event, "teacher", "admin/enseignants/", { titre: teacherTitle, nom_complet: teacherName, statut: "ACTIF" }, () => { setTeacherTitle(""); setTeacherName(""); }, teachers.reload)}><Input label="Titre" value={teacherTitle} onChange={(event) => setTeacherTitle(event.target.value)} placeholder="Dr" /><Input label="Nom complet" required value={teacherName} onChange={(event) => setTeacherName(event.target.value)} /><Button type="submit" size="sm" isLoading={busy === "teacher"}><Plus className="h-4 w-4" />Ajouter</Button></form><div className="mt-4 max-h-64 space-y-2 overflow-auto">{teacherRows.map((item) => <Row key={item.id} name={`${item.titre} ${item.nom_complet}`.trim()} detail={item.statut} busy={busy === item.id} onRename={(value) => renameReference(`admin/enseignants/${item.id}/`, "nom_complet", value)} onArchive={() => archiveReference("enseignants", item.id)} />)}{teacherRows.length === 0 && <Empty label="Aucun enseignant au répertoire." />}</div></CardContent></Card>
    </div>
  </>;
}

function Row({ name, detail, badge, action, busy = false, onRename, onArchive }: { name: string; detail: string; badge?: string; action?: React.ReactNode; busy?: boolean; onRename?: (value: string) => Promise<boolean>; onArchive?: () => void }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(name);
  const [saving, setSaving] = useState(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!onRename || !value.trim()) return;
    setSaving(true);
    try { if (await onRename(value)) setEditing(false); }
    finally { setSaving(false); }
  }
  return <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2.5"><div className="min-w-0 flex-1">{editing ? <form className="flex max-w-xl items-center gap-2" onSubmit={(event) => void save(event)}><input aria-label={`Nouveau nom pour ${name}`} autoFocus value={value} onChange={(event) => setValue(event.target.value)} className="h-9 min-w-0 flex-1 rounded-lg border border-border bg-background px-3 text-sm outline-none focus:border-primary" /><Button size="sm" type="submit" disabled={saving || !value.trim()} aria-label="Enregistrer le nom">{saving ? "…" : <Check className="h-4 w-4" />}</Button><Button size="sm" variant="ghost" type="button" disabled={saving} aria-label="Annuler" onClick={() => { setValue(name); setEditing(false); }}><X className="h-4 w-4" /></Button></form> : <><p className="truncate text-sm font-medium">{name}</p><p className="truncate text-xs text-muted-foreground">{detail}</p></>}</div><span className="flex items-center gap-2">{badge && <Badge variant={badge === "Active" || badge === "Année courante" ? "success" : "secondary"}>{badge}</Badge>}{action}{onRename && !editing && <Button size="sm" variant="outline" disabled={busy} onClick={() => { setValue(name); setEditing(true); }}><Pencil className="h-3.5 w-3.5" /><span className="hidden sm:inline">Renommer</span></Button>}{onArchive && <Button size="sm" variant="ghost" disabled={busy} onClick={onArchive} aria-label={`Archiver ${name}`} title="Archiver"><Archive className="h-3.5 w-3.5" /></Button>}</span></div>;
}
function Empty({ label }: { label: string }) { return <p className="py-4 text-center text-xs text-muted-foreground">{label}</p>; }
