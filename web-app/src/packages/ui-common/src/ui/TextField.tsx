import type { InputHTMLAttributes, ReactNode } from "react";

export type TextFieldProps = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "size"
> & {
  label: ReactNode;
  error?: ReactNode;
  hideLabel?: boolean;
};

export function TextField({
  label,
  error,
  hideLabel = false,
  className = "",
  id,
  ...props
}: TextFieldProps) {
  return (
    <label
      className={`block text-xs font-semibold tracking-wide text-slate-600 ${hideLabel ? "mb-4" : "mb-5"}`}
    >
      <span className={hideLabel ? "sr-only" : undefined}>{label}</span>
      <input
        id={id}
        className={`ui-text-field ${hideLabel ? "" : "mt-2"} ${error ? "ui-text-field-error" : ""} ${className}`}
        aria-invalid={Boolean(error)}
        {...props}
      />
      {error && (
        <span className="mt-1.5 block text-xs font-normal tracking-normal text-rose-600">
          {error}
        </span>
      )}
    </label>
  );
}
