import { AlertOctagon, Inbox, RotateCw } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div className="min-w-0 space-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="text-muted-foreground max-w-3xl text-sm">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  children,
  action,
}: {
  icon?: ReactNode;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="border-border-strong bg-surface flex flex-col items-center gap-2 rounded-lg border border-dashed px-6 py-12 text-center">
      <div className="bg-primary-soft text-primary-soft-foreground mb-2 flex size-12 items-center justify-center rounded-full">
        {icon ?? <Inbox className="size-6" aria-hidden="true" />}
      </div>
      <h2 className="text-base font-semibold">{title}</h2>
      {children && <p className="text-muted-foreground max-w-md text-sm">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({
  title = "Something went wrong",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="border-danger-border bg-danger-soft flex flex-col items-center gap-2 rounded-lg border px-6 py-10 text-center"
    >
      <AlertOctagon className="text-danger mb-2 size-8" aria-hidden="true" />
      <h2 className="text-danger text-base font-semibold">{title}</h2>
      <p className="text-foreground max-w-lg text-sm">{message}</p>
      {message.toLowerCase().includes("fetch") && (
        <p className="text-muted-foreground max-w-lg text-xs">
          Is the API running on port 8103? Start it with the command in the README.
        </p>
      )}
      {onRetry && (
        <Button variant="secondary" size="sm" className="mt-4" onClick={onRetry}>
          <RotateCw aria-hidden="true" /> Try again
        </Button>
      )}
    </div>
  );
}

/** Placeholder rows while a list loads. */
export function LoadingRows({ rows = 4, label = "Loading" }: { rows?: number; label?: string }) {
  return (
    <div role="status" aria-label={label} className="space-y-2">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-12 w-full" />
      ))}
      <span className="sr-only">{label}…</span>
    </div>
  );
}
