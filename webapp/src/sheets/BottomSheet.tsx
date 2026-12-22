import type { ReactNode } from "react";
import { CloseIcon } from "../components/Icons";

export function BottomSheet({
  open,
  title,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  if (!open) return null;
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet-panel" onClick={(e) => e.stopPropagation()}>
        <div className="sheet-handle" />
        <div className="sheet-header">
          <strong style={{ fontSize: 14, fontWeight: 700, color: "var(--text-1)" }}>{title}</strong>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
            <CloseIcon size={15} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
