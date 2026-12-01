import { useCallback, useRef } from "react";
import type { ButtonHTMLAttributes } from "react";

export type ButtonVariant =
  | "primary"
  | "secondary"
  | "danger"
  | "dangerGhost"
  | "ghost";

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: "sm" | "md";
  /** Immediately run the first click and ignore further clicks during this window. */
  cooldownMs?: number;
};

const variants: Record<ButtonVariant, string> = {
  primary:
    "bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow-md shadow-blue-600/20 hover:-translate-y-0.5 hover:shadow-lg active:scale-[0.98]",
  secondary:
    "bg-slate-100 text-slate-600 hover:bg-slate-200 active:scale-[0.98]",
  danger:
    "bg-rose-600 text-white shadow-md shadow-rose-600/20 hover:bg-rose-700 active:scale-[0.98]",
  dangerGhost:
    "text-rose-600 hover:bg-rose-50 hover:text-rose-700 active:scale-[0.98]",
  ghost: "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
};

const sizes = {
  sm: "min-h-9 rounded-xl px-4 py-2 text-sm",
  md: "min-h-11 rounded-2xl px-5 py-2.5 text-sm",
};

export function Button({
  variant = "primary",
  size = "md",
  cooldownMs = 0,
  className = "",
  type = "button",
  onClick,
  ...props
}: ButtonProps) {
  const lastClickAtRef = useRef(Number.NEGATIVE_INFINITY);
  const handleClick = useCallback<
    NonNullable<ButtonHTMLAttributes<HTMLButtonElement>["onClick"]>
  >(
    (event) => {
      if (cooldownMs > 0) {
        const now = Date.now();
        if (now - lastClickAtRef.current < cooldownMs) return;
        lastClickAtRef.current = now;
      }
      onClick?.(event);
    },
    [cooldownMs, onClick],
  );

  return (
    <button
      type={type}
      onClick={handleClick}
      className={`inline-flex items-center justify-center gap-2 font-semibold transition duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:transform-none disabled:hover:shadow-none ${sizes[size]} ${variants[variant]} ${className}`}
      {...props}
    />
  );
}
