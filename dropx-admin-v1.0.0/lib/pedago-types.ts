export type Page<T> = { count: number; next: string | null; previous: string | null; results: T[] };

export type DashboardKpis = {
  genere_le: string;
  filtres: Record<string, string | number | null>;
  seances: {
    programmees: number;
    echues: number;
    echues_declarees: number;
    effectuees: number;
    non_renseignees: number;
    taux_declaration: number | null;
    minutes_programmees: number;
    minutes_effectuees: number;
    minutes_non_dispensees: Record<string, number>;
  };
  modules: {
    total: number;
    volume_officiel_minutes: number;
    effectue_minutes: number;
    restant_minutes: number;
    depassement_minutes: number;
    heures_echues_programmees_minutes: number;
    ecart_effectue_vs_echu_minutes: number;
    capacite_future_minutes: number;
  };
};

export type DashboardSeries = {
  heures: { date: string; minutes_programmees: number; minutes_effectuees: number }[];
  progression_modules: {
    module_id: string;
    module: string;
    classe_id: string;
    effectue_minutes: number;
    volume_minutes: number;
    taux_effectue: number;
    statut: string;
  }[];
};

export type AttentionItem = {
  module_id: string;
  module: string;
  classe_id: string;
  classe: string;
  semestre: number;
  volume_officiel_minutes: number;
  effectue_minutes: number;
  restant_minutes: number;
  taux_effectue: number;
  statut: string;
  raison_codes: string[];
  seances_non_renseignees: number;
};

export type ModuleProgress = {
  id: string;
  classe_id: string;
  semestre: number;
  code: string;
  intitule_officiel: string;
  volume_minutes: number;
  statut: string;
  heures_effectuees_min: number;
  heures_restantes_min: number;
  depassement_min: number;
  taux_effectue: number;
  heures_echues_programmees_min: number;
  ecart_effectue_vs_echu_min: number;
  capacite_future_min: number;
  dernier_examen_type?: "PROGRAMME" | "REPROGRAMME" | "COMPOSE" | "ANNULE" | null;
  dernier_examen_date?: string | null;
};

export type ModuleScheduleEntry = {
  id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  duree_minutes: number;
  numero_semaine: number;
  numero_version: number;
  statut_version: string;
  intitule_source: string;
  enseignant_source: string;
  enseignant_nom: string | null;
  est_version_courante: boolean;
  statut_declaration: string | null;
};

export type ModuleLifecycleEvent = {
  id: string;
  type: string;
  observation_ou_justification: string;
  heures_effectuees_min: number;
  heures_restantes_min: number;
  acteur_type: string;
  le: string;
};

export type ModuleDetail = ModuleProgress & {
  seances_programmees: ModuleScheduleEntry[];
  historique_programmation: ModuleScheduleEntry[];
  evenements_fin: ModuleLifecycleEvent[];
};

export type Seance = {
  id: string;
  classe_id: string;
  version_id: string;
  seance_id: string;
  date: string;
  heure_debut: string;
  heure_fin: string;
  duree_minutes: number;
  module_id: string | null;
  intitule_source: string;
  enseignant_source: string;
  type_seance: string;
  statut_suivi: string;
  conflit_revision: boolean;
};

export type ImportDocument = {
  id: string;
  classe_cible_id: string | null;
  classe_detectee_id: string | null;
  etat: string;
  identification: string | null;
  score: number | null;
  resultat_json: Record<string, unknown> | null;
  decisions_humaines_json: Record<string, unknown> | null;
  anomalies_json: unknown[];
  code_erreur: string | null;
  fichier_url: string;
  fichier_url_expire_dans_secondes: number;
  created_at: string;
};

export type Alert = {
  id: string;
  type: string;
  canal: string;
  payload: Record<string, unknown>;
  module_intitule: string | null;
  cree_le: string;
  lue_le: string | null;
};

export type AlertPage = Page<Alert> & { unread_count: number };

export function formatMinutes(minutes: number): string {
  const safe = Math.max(0, Math.round(minutes));
  const hours = Math.floor(safe / 60);
  const rest = safe % 60;
  if (hours === 0) return `${rest} min`;
  if (rest === 0) return `${hours} h`;
  return `${hours} h ${rest} min`;
}

export function classQuery(classId: string): string {
  return classId ? `?classe=${encodeURIComponent(classId)}` : "";
}
