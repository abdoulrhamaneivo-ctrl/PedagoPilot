import type { NavGroup } from "@/types";
import {
  BarChart3,
  Bell,
  BookOpen,
  Calendar,
  CalendarDays,
  CheckSquare,
  FileSearch,
  FileText,
  History,
  LayoutDashboard,
  MessageSquare,
  Users,
} from "lucide-react";

export const navigation: NavGroup[] = [
  {
    label: "Pilotage",
    items: [{ title: "Tableau de bord", href: "/dashboard", icon: LayoutDashboard }],
  },
  {
    label: "Suivi pédagogique",
    items: [
      { title: "Calendrier", href: "/app/calendar", icon: Calendar },
      { title: "Planning officiel", href: "/app/planning", icon: CalendarDays },
      { title: "Imports PDF", href: "/app/imports", icon: FileText },
      { title: "Déclarations", href: "/app/declarations", icon: CheckSquare },
      { title: "Historique des déclarations", href: "/app/historique", icon: FileText },
      { title: "Modules et progression", href: "/app/modules", icon: BookOpen },
    ],
  },
  {
    label: "Outils",
    items: [
      { title: "Assistant pédagogique", href: "/app/chat", icon: MessageSquare },
      { title: "Alertes", href: "/app/alertes", icon: Bell },
      { title: "Rapports", href: "/app/rapports", icon: BarChart3 },
    ],
  },
  {
    label: "Administration",
    items: [
      { title: "Comptes et affectations", href: "/admin/utilisateurs", icon: Users },
      { title: "Importer un planning", href: "/app/imports", icon: FileText },
      { title: "Référentiels", href: "/admin/referentiels", icon: BookOpen },
      { title: "Seuils d’alerte", href: "/admin/alertes", icon: Bell },
      { title: "Journal d’audit", href: "/admin/audit", icon: FileSearch },
      { title: "Semaines précédentes", href: "/admin/rattrapages", icon: History },
    ],
  },
];
