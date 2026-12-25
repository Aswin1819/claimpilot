"use client";

import * as RadioGroupPrimitive from "@radix-ui/react-radio-group";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

export function RadioGroup({ className, ...props }: ComponentProps<typeof RadioGroupPrimitive.Root>) {
  return <RadioGroupPrimitive.Root className={cn("grid gap-2", className)} {...props} />;
}

/** A selectable card: the whole tile is the radio, so it's a large touch target. */
export function RadioCard({ className, children, ...props }: ComponentProps<typeof RadioGroupPrimitive.Item>) {
  return (
    <RadioGroupPrimitive.Item
      className={cn(
        "border-border-strong bg-surface hover:bg-surface-muted flex items-start gap-3 rounded-md border px-4 py-3 text-left text-sm transition-colors",
        "data-[state=checked]:border-primary data-[state=checked]:bg-primary-soft data-[state=checked]:ring-primary data-[state=checked]:ring-1",
        "disabled:cursor-not-allowed disabled:opacity-60",
        className,
      )}
      {...props}
    >
      <span className="border-border-strong bg-surface mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border">
        <RadioGroupPrimitive.Indicator className="bg-primary size-2 rounded-full" />
      </span>
      <span className="min-w-0">{children}</span>
    </RadioGroupPrimitive.Item>
  );
}
