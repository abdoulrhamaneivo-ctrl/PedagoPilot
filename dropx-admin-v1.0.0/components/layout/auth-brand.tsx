import { cn } from "@/lib/utils";
import Image from "next/image";
import Link from "next/link";

export function AuthBrand({ className }: { className?: string }) {
  return (
    <Link
      href="/dashboard"
      aria-label="PÉDAGO PILOT · EMSP Abidjan"
      className={cn(
        "inline-flex w-fit items-center rounded-xl border border-border/70 bg-white px-3 py-1 shadow-sm",
        className,
      )}
    >
      <Image
        src="/brand/pedago-pilot-logo.png"
        alt=""
        width={180}
        height={128}
        priority
        className="h-[82px] w-[118px] object-contain"
      />
    </Link>
  );
}
