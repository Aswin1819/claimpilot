import { cva, type VariantProps } from "class-variance-authority";
import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";
import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

const alertVariants = cva(
  "flex gap-3 rounded-md border px-4 py-3 text-sm [&>svg]:mt-0.5 [&>svg]:size-4 [&>svg]:shrink-0",
  {
    variants: {
      tone: {
        success: "border-success-border bg-success-soft text-success",
        warning: "border-warning-border bg-warning-soft text-warning",
        danger: "border-danger-border bg-danger-soft text-danger",
        info: "border-info-border bg-info-soft text-info",
      },
    },
    defaultVariants: { tone: "info" },
  },
);

const ICONS = { success: CheckCircle2, warning: AlertTriangle, danger: XCircle, info: Info };

export interface AlertProps extends Omit<HTMLAttributes<HTMLDivElement>, "title">, VariantProps<typeof alertVariants> {
  title?: ReactNode;
  icon?: ReactNode;
}

/** A message box. Colour always comes with an icon and words, never colour alone. */
export function Alert({ className, tone = "info", title, icon, children, ...props }: AlertProps) {
  const Icon = ICONS[tone ?? "info"];
  return (
    <div className={cn(alertVariants({ tone }), className)} {...props}>
      {icon ?? <Icon aria-hidden="true" />}
      <div className="min-w-0 space-y-1">
        {title && <p className="font-semibold">{title}</p>}
        {children && <div className="text-foreground/90 dark:text-foreground/90">{children}</div>}
      </div>
    </div>
  );
}
