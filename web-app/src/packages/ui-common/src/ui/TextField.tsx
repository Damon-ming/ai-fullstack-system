import type { InputHTMLAttributes, ReactNode } from "react";

export type TextFieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "size"> & {
  label: ReactNode;
  error?: ReactNode;
};

export function TextField({
  label,
  error,
  className = "",
  id,
  ...props
}: TextFieldProps) {
  return (
    <label className="mb-5 block text-xs font-semibold tracking-wide text-slate-600">
      {label}
      <input
        id={id}
        className={`ui-text-field mt-2 ${error ? "ui-text-field-error" : ""} ${className}`}
        aria-invalid={Boolean(error)}
        {...props}
      />
      {error && <span className="mt-1.5 block text-xs font-normal tracking-normal text-rose-600">{error}</span>}
    </label>
  );
}
