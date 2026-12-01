import { useEffect } from "react";
import type { ReactNode } from "react";

export type DialogProps = Readonly<{
  children: ReactNode;
  onClose?: () => void;
  labelledBy?: string;
  describedBy?: string;
  role?: "dialog" | "alertdialog";
  zIndex?: number;
  overlayClassName?: string;
  panelClassName?: string;
}>;

export function Dialog({
  children,
  onClose,
  labelledBy,
  describedBy,
  role = "dialog",
  zIndex = 30,
  overlayClassName = "",
  panelClassName = "",
}: DialogProps) {
  useEffect(() => {
    if (!onClose) return;

    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  return (
    <div
      className={`ui-dialog-overlay ${overlayClassName}`}
      style={{ zIndex }}
      onClick={onClose}
    >
      <section
        role={role}
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        className={`ui-dialog-panel ${panelClassName}`}
        onClick={(event) => event.stopPropagation()}
      >
        {children}
      </section>
    </div>
  );
}
