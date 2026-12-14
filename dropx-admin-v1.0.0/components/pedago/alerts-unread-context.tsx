"use client";

import type { AlertPage } from "@/lib/pedago-types";
import { useApiResource } from "@/lib/use-api-resource";
import { createContext, useContext, useEffect } from "react";

type AlertsUnreadContextValue = { unreadCount: number };

const AlertsUnreadContext = createContext<AlertsUnreadContextValue>({ unreadCount: 0 });

export function AlertsUnreadProvider({ children }: { children: React.ReactNode }) {
  const { data, reload } = useApiResource<AlertPage>("alertes/?page_size=1");

  useEffect(() => {
    window.addEventListener("pedago:alerts-updated", reload);
    return () => window.removeEventListener("pedago:alerts-updated", reload);
  }, [reload]);

  return (
    <AlertsUnreadContext.Provider value={{ unreadCount: data?.unread_count ?? 0 }}>
      {children}
    </AlertsUnreadContext.Provider>
  );
}

export function useAlertsUnread() {
  return useContext(AlertsUnreadContext);
}
