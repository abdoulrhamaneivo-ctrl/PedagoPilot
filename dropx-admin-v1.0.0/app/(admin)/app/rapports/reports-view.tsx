"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, createUuid, messageForError } from "@/lib/api-client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Download, FileBarChart2, RefreshCw } from "lucide-react";

type Report = { id: string; type: string; format: string; etat: string; nombre_lignes: number; cree_le: string; genere_le: string | null; expire_le: string | null; code_erreur: string; download_url: string | null };

const formatsByType: Record<string, string[]> = {
  BILAN_PERIODE: ["PDF", "XLSX"],
  HEURES_NON_DISPENSEES: ["PDF", "XLSX", "CSV"],
  JOURNAL_DECLARATIONS: ["PDF", "CSV"],
};
const reportTypes = [
  { value: "BILAN_PERIODE", label: "Bilan pédagogique de période" },
  { value: "HEURES_NON_DISPENSEES", label: "Heures non dispensées" },
  { value: "JOURNAL_DECLARATIONS", label: "Journal des déclarations signées" },
];
const stateLabels: Record<string, string> = { EN_ATTENTE: "En attente", EN_COURS: "Génération en cours", TERMINE: "Prêt à télécharger", ECHEC: "Échec", EXPIRE: "Expiré" };

export function ReportsView() {
  const { user, selectedClassId, selectedClass } = useSession();
  const [type, setType] = useState("BILAN_PERIODE");
  const [format, setFormat] = useState("XLSX");
  const [reportScope, setReportScope] = useState<"CLASSE" | "TOUTES">("CLASSE");
  const [du, setDu] = useState("");
  const [au, setAu] = useState("");
  const [reports, setReports] = useState<Report[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [loadedClassId, setLoadedClassId] = useState("");
  const [loadedUserId, setLoadedUserId] = useState("");
  const userId = user?.id ?? "";
  const canUseReports = user?.role === "DIRECTEUR" || user?.role === "DELEGUE";
  const effectiveScope = user?.role === "DIRECTEUR" && reportScope === "TOUTES"
    ? "__toutes__"
    : selectedClassId;
  const classRef = useRef(effectiveScope);
  const userRef = useRef(userId);
  const historyLoading = Boolean(
    canUseReports && (loadedClassId !== effectiveScope || loadedUserId !== userId),
  );
  const visibleReports = canUseReports && loadedClassId === effectiveScope && loadedUserId === userId
    ? reports
    : [];
  const visibleHistoryError = canUseReports && loadedClassId === effectiveScope && loadedUserId === userId
    ? historyError
    : "";

  useEffect(() => {
    classRef.current = effectiveScope;
  }, [effectiveScope]);

  useEffect(() => {
    userRef.current = userId;
  }, [userId]);

  useEffect(() => {
    if (!userId || !canUseReports) return;
    let cancelled = false;

    async function loadHistory() {
      try {
        const query = new URLSearchParams();
        if (effectiveScope !== "__toutes__" && selectedClassId) query.set("classe_id", selectedClassId);
        const path = query.size ? `reports/?${query}` : "reports/";
        const result = await apiRequest<Report[]>(path);
        if (cancelled) return;
        setReports(result);
        setHistoryError("");
      } catch (cause) {
        if (!cancelled) {
          setReports([]);
          setHistoryError(messageForError(cause));
        }
      } finally {
        if (!cancelled) {
          setLoadedClassId(effectiveScope);
          setLoadedUserId(userId);
        }
      }
    }

    void loadHistory();
    return () => { cancelled = true; };
  }, [canUseReports, effectiveScope, selectedClassId, userId]);

  async function createReport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canUseReports || historyLoading) return;
    const requestedClassId = effectiveScope;
    const requestedUserId = userId;
    setBusy(true);
    setError("");
    try {
      const report = await apiRequest<Report>("reports/", {
        method: "POST",
        headers: { "Idempotency-Key": createUuid() },
        body: JSON.stringify({ type, format, parametres: { du, au, ...(effectiveScope !== "__toutes__" && selectedClassId ? { classe: selectedClassId } : {}) } }),
      });
      if (classRef.current === requestedClassId && userRef.current === requestedUserId) {
        setReports((items) => [report, ...items.filter((item) => item.id !== report.id)]);
      }
    } catch (cause) {
      if (classRef.current === requestedClassId && userRef.current === requestedUserId) {
        setError(messageForError(cause));
      }
    } finally {
      setBusy(false);
    }
  }

  async function refreshReport(report: Report) {
    try {
      const response = await fetch(`/api/v1/reports/${report.id}/`, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`Le serveur a répondu avec le code ${response.status}.`);
      const contentType = response.headers.get("content-type") ?? "";
      if (contentType.includes("application/json")) {
        const current = (await response.json()) as Report;
        setReports((items) => items.map((item) => item.id === report.id ? current : item));
      } else {
        setReports((items) => items.map((item) => item.id === report.id ? { ...item, etat: "TERMINE" } : item));
      }
    } catch (cause) {
      setError(messageForError(cause));
    }
  }

  function changeType(value: string) {
    setType(value);
    const allowed = formatsByType[value];
    if (value === "BILAN_PERIODE") setFormat("XLSX");
    else if (!allowed.includes(format)) setFormat(allowed[0]);
  }

  return (
    <>
      <PageHeader title="Rapports" description="Produisez et retrouvez vos exports à partir des déclarations et des plannings officiels." />
      <div className="mt-5 grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(330px,0.8fr)]">
        <Card>
          <CardHeader><CardTitle>Créer un rapport</CardTitle><p className="mt-1 text-xs text-muted-foreground">Les dates sélectionnées sont inclusives. Les semaines de planning ne sont jamais déduites en ISO.</p></CardHeader>
          <CardContent><form onSubmit={createReport} className="space-y-4">
            <Select label="Type de rapport" value={type} onChange={(event) => changeType(event.target.value)}>{reportTypes.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</Select>
            {user?.role === "DIRECTEUR" && <Select label="Périmètre du rapport" value={reportScope} onChange={(event) => setReportScope(event.target.value as "CLASSE" | "TOUTES")}>
              <option value="CLASSE">Classe active · {selectedClass?.nom ?? "à sélectionner"}</option>
              <option value="TOUTES">Toutes les classes de mon périmètre</option>
            </Select>}
            <div className="grid gap-3 sm:grid-cols-2"><Input label="Du" type="date" required value={du} onChange={(event) => setDu(event.target.value)} /><Input label="Au" type="date" required value={au} onChange={(event) => setAu(event.target.value)} /></div>
            <Select label="Format" value={format} onChange={(event) => setFormat(event.target.value)}>{formatsByType[type].map((item) => <option key={item}>{item}</option>)}</Select>
            <div className="rounded-lg bg-primary/5 px-3 py-2.5 text-xs leading-relaxed text-muted-foreground">Périmètre : <span className="font-medium text-foreground">{effectiveScope === "__toutes__" ? "toutes les classes autorisées · une feuille Excel par classe" : selectedClass?.nom ?? "classe active"}</span>. Le serveur applique vos permissions.</div>
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <Button type="submit" isLoading={busy} disabled={busy || historyLoading || !canUseReports || !du || !au || au < du}><FileBarChart2 className="h-4 w-4" />Générer le rapport</Button>
          </form></CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-3"><div><CardTitle>Historique des exports</CardTitle><p className="mt-1 text-xs text-muted-foreground">L’historique reste associé à votre compte et au périmètre choisi.</p></div><Badge variant="outline">{visibleReports.length}</Badge></CardHeader>
          <CardContent>
            {historyLoading ? <p className="py-12 text-center text-sm text-muted-foreground">Chargement de l’historique…</p> : visibleHistoryError ? <p role="alert" className="py-8 text-center text-sm text-destructive">{visibleHistoryError}</p> : visibleReports.length === 0 ? <div className="py-12 text-center"><FileBarChart2 className="mx-auto h-7 w-7 text-muted-foreground" /><p className="mt-3 text-sm font-medium">{selectedClass ? "Aucun rapport pour ce périmètre" : "Aucun rapport pour le moment"}</p><p className="mt-1 text-xs text-muted-foreground">Un export apparaîtra ici après sa création.</p></div> : <div className="overflow-x-auto"><table className="data-table w-full min-w-[680px] text-left"><thead><tr><th>Rapport</th><th>Créé le</th><th>Format</th><th>État</th><th className="text-right">Action</th></tr></thead><tbody>{visibleReports.map((report) => <tr key={report.id}><td className="max-w-[240px] text-sm font-medium">{reportTypes.find((item) => item.value === report.type)?.label ?? report.type}</td><td className="whitespace-nowrap text-xs">{new Date(report.cree_le).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short", timeZone: "Africa/Abidjan" })}</td><td><Badge variant="outline">{report.format}</Badge></td><td><Badge variant={report.etat === "TERMINE" ? "success" : report.etat === "ECHEC" ? "destructive" : "warning"}>{stateLabels[report.etat] ?? report.etat}</Badge>{report.etat === "ECHEC" && <p className="mt-1 max-w-[220px] text-2xs text-destructive">{report.code_erreur || "Échec de génération"}</p>}</td><td className="text-right">{report.etat === "TERMINE" ? <a href={`/api/v1/reports/${report.id}/`} className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-primary px-2.5 text-xs font-medium text-primary-foreground transition-colors hover:bg-primary-600"><Download className="h-3.5 w-3.5" />Télécharger</a> : report.etat === "EN_ATTENTE" || report.etat === "EN_COURS" ? <Button size="sm" variant="outline" onClick={() => void refreshReport(report)}><RefreshCw className="h-3.5 w-3.5" />Actualiser</Button> : <span className="text-xs text-muted-foreground">Indisponible</span>}</td></tr>)}</tbody></table></div>}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
