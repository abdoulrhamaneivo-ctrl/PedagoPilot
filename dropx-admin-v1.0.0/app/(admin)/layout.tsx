import { Footer } from "@/components/layout/footer";
import { Header } from "@/components/layout/header";
import { Sidebar } from "@/components/layout/sidebar";
import { FirstConnectionGuide } from "@/components/pedago/first-connection-guide";
import { AlertsUnreadProvider } from "@/components/pedago/alerts-unread-context";
import { SessionGate, SessionProvider } from "@/components/pedago/session-context";

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  return (
    <SessionProvider>
      <SessionGate>
        <AlertsUnreadProvider>
          <>
            <div className="flex h-screen overflow-hidden">
              <Sidebar />
              <div className="flex flex-1 flex-col overflow-hidden">
                <Header />
                <main className="flex-1 overflow-y-auto p-4 lg:p-6">
                  {children}
                  <Footer />
                </main>
              </div>
            </div>
            {/* The guide lives behind the authenticated/password-change gate. */}
            <FirstConnectionGuide />
          </>
        </AlertsUnreadProvider>
      </SessionGate>
    </SessionProvider>
  );
}
