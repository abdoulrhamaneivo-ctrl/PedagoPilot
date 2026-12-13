import { cn } from "@/lib/utils";

export function BrandCredit({ className }: { className?: string }) {
  return (
    <p className={cn("text-xs text-muted-foreground", className)}>
      Designed &amp; developed by{" "}
      <a
        href="https://datadropx.net"
        target="_blank"
        rel="noopener noreferrer"
        className="font-medium text-muted-foreground underline-offset-2 hover:underline"
      >
        DataDropX
      </a>{" "}
    </p>
  );
}

export function Footer() {
  return (
    <footer className="mt-8 flex flex-col gap-2 border-t border-border/80 pt-4 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
      <span>
        &copy; {new Date().getFullYear()} École Multinationale Supérieure des
        Postes · PÉDAGO PILOT
      </span>
    </footer>
  );
}
