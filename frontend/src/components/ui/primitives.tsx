"use client";

import React from "react";
import { X } from "lucide-react";

export function Card({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`rounded-[12px] border border-[#E7E4DC] bg-white ${className}`}
    >
      {children}
    </div>
  );
}

export function Eyebrow({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`text-[11px] font-medium uppercase tracking-[0.08em] text-[#626962] ${className}`}
    >
      {children}
    </div>
  );
}

type ButtonVariant = "primary" | "accent" | "secondary" | "danger" | "ghost";
type ButtonSize = "sm" | "md";

export function Button({
  children,
  variant = "secondary",
  size = "md",
  className = "",
  disabled,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: ButtonSize;
}) {
  const base =
    "inline-flex items-center justify-center gap-2 rounded-[8px] font-medium bb-transition-panel focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0F5C48] disabled:cursor-not-allowed disabled:opacity-50";

  const sizes: Record<ButtonSize, string> = {
    sm: "h-8 px-3 text-[12.5px]",
    md: "h-9 px-4 text-[13.5px]",
  };

  const variants: Record<ButtonVariant, string> = {
    primary: "bg-[#0F5C48] text-white hover:bg-[#137058]",
    accent: "bg-[#C7F464] text-[#0C291E] hover:bg-[#B5E64D]",
    secondary:
      "border border-[#E7E4DC] bg-white text-[#161A17] hover:bg-[#F5F2EA]",
    danger:
      "border border-[#F1C5C2] bg-white text-[#C2362F] hover:bg-[#FDF3F2]",
    ghost: "text-[#434943] hover:bg-[#F5F2EA] hover:text-[#161A17]",
  };

  return (
    <button
      className={`${base} ${sizes[size]} ${variants[variant]} ${className}`}
      disabled={disabled}
      {...props}
    >
      {children}
    </button>
  );
}

type Tone = "neutral" | "success" | "warning" | "error" | "lime" | "forest";

export function StatusPill({
  label,
  tone = "neutral",
  className = "",
}: {
  label: string;
  tone?: Tone;
  className?: string;
}) {
  const tones: Record<Tone, string> = {
    neutral: "border-[#E7E4DC] bg-[#F5F2EA] text-[#434943]",
    success: "border-[#BCE2D2] bg-[#EFF8F4] text-[#187A56]",
    warning: "border-[#F2D7AE] bg-[#FEF7EC] text-[#B76F0F]",
    error: "border-[#F1C5C2] bg-[#FDF3F2] text-[#C2362F]",
    lime: "border-[#B5E64D] bg-[#C7F464] text-[#0C291E]",
    forest: "border-[#164432] bg-[#0C291E] text-[#FBF9F5]",
  };

  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium leading-4 ${tones[tone]} ${className}`}
    >
      {label}
    </span>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-[12px] border border-dashed border-[#D5D0C4] bg-white/70 px-6 py-12 text-center">
      {icon && (
        <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full border border-[#E7E4DC] bg-[#F5F2EA] text-[#0F5C48]">
          {icon}
        </div>
      )}
      <h3 className="font-editorial text-[20px] font-normal text-[#161A17]">
        {title}
      </h3>
      <p className="mt-1.5 max-w-md text-[13.5px] leading-relaxed text-[#626962]">
        {description}
      </p>
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  confirmVariant = "primary",
  busy = false,
  onCancel,
  onConfirm,
  children,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  confirmVariant?: ButtonVariant;
  busy?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  children?: React.ReactNode;
}) {
  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#0C291E]/45 p-4 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="bb-dialog-title"
    >
      <div className="bb-dialog-enter w-full max-w-md rounded-[12px] border border-[#E7E4DC] bg-white p-6 shadow-xl">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2
              id="bb-dialog-title"
              className="font-editorial text-[22px] font-normal text-[#161A17]"
            >
              {title}
            </h2>
            <p className="mt-1 text-[13.5px] leading-relaxed text-[#626962]">
              {description}
            </p>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="rounded-[6px] p-1 text-[#626962] hover:bg-[#F5F2EA] hover:text-[#161A17]"
            aria-label="Close dialog"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {children && <div className="mt-4">{children}</div>}

        <div className="mt-6 flex items-center justify-end gap-2.5">
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button variant={confirmVariant} onClick={onConfirm} disabled={busy}>
            {busy ? "Working..." : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
