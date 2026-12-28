import { useEffect, useRef, useState } from "react";
import type { AppLanguage } from "../i18n";

export interface ConfirmDialogOptions {
  open: boolean;
  lang?: AppLanguage;
  title: string;
  description?: string;
  confirmLabel: string;
  cancelLabel?: string;
  variant?: "danger" | "primary" | "warn";
  inputLabel?: string;
  inputDefault?: string;
  inputMinLength?: number;
  checkboxLabel?: string;
  onConfirm: (result: { inputValue: string; checked: boolean }) => void;
  onClose: () => void;
}

export function ConfirmDialog({
  open,
  lang = "fa",
  title,
  description,
  confirmLabel,
  cancelLabel,
  variant = "primary",
  inputLabel,
  inputDefault = "",
  inputMinLength = 0,
  checkboxLabel,
  onConfirm,
  onClose,
}: ConfirmDialogOptions) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [inputValue, setInputValue] = useState(inputDefault);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (open) {
      setInputValue(inputDefault);
      setChecked(false);
      if (!el.open) {
        try {
          el.showModal();
        } catch {
          // fallback if already open
        }
      }
    } else if (el.open) {
      el.close();
    }
  }, [open, inputDefault]);

  const inputInvalid = Boolean(inputLabel && inputValue.trim().length < inputMinLength);

  return (
    <dialog
      ref={dialogRef}
      className="confirm-dialog"
      dir={lang === "fa" ? "rtl" : "ltr"}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) onClose();
      }}
    >
      <div className="confirm-dialog-body">
        <h3 className="confirm-dialog-title">{title}</h3>
        {description && <p className="confirm-dialog-desc">{description}</p>}

        {inputLabel && (
          <label className="confirm-dialog-field">
            <span>{inputLabel}</span>
            <input
              type="text"
              className="search-input"
              style={{ marginBottom: 0 }}
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
            />
          </label>
        )}

        {checkboxLabel && (
          <label className="confirm-dialog-check">
            <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
            <span>{checkboxLabel}</span>
          </label>
        )}

        <div className="confirm-dialog-actions">
          <button type="button" className="btn" style={{ flex: 1, minBlockSize: 42 }} onClick={onClose}>
            {cancelLabel ?? (lang === "fa" ? "انصراف" : "Cancel")}
          </button>
          <button
            type="button"
            className={`btn ${variant === "danger" ? "btn-bear" : "btn-primary"}`}
            style={{ flex: 1, minBlockSize: 42, fontWeight: 700 }}
            disabled={inputInvalid}
            onClick={() => onConfirm({ inputValue: inputValue.trim(), checked })}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
