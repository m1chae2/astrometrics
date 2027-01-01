import React from 'react';
import '../styles/ConfirmDialog.css';
import { Button, ButtonVariant } from './Button';

export interface Props {
  open: boolean;
  title?: string;
  message?: string;
  /** Names to list under the message, such as the files a delete removes. */
  items?: string[];
  confirmLabel?: string;
  /** The fill of the confirm button. Leave it out for the red one of a delete; `primary` suits a harmless step. */
  confirmVariant?: Extract<ButtonVariant, 'danger' | 'primary'>;
  cancelLabel?: string;
  /** The label of a second way to go on, shown before the confirm button. */
  alternativeLabel?: string;
  /** Called when the user picks the second way. */
  onAlternative?: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * Minimal, dependency-free confirm dialog.
 * Uses standard BEM button classes and styled via `ConfirmDialog.css`.
 */
export const ConfirmDialog: React.FC<Props> = ({
  open,
  title = 'Confirm',
  message = 'Are you sure?',
  items = [],
  confirmLabel = 'Delete',
  confirmVariant = 'danger',
  cancelLabel = 'Cancel',
  alternativeLabel,
  onAlternative,
  onConfirm,
  onCancel,
}) => {
  if (!open) return null;

  return (
    <div className="confirm-overlay" role="dialog" aria-modal="true" aria-label={title}>
      <div className="confirm-backdrop" aria-hidden="true" />
      <div className="confirm-dialog">
        <h3>{title}</h3>
        <div className="confirm-body">{message}</div>
        {items.length > 0 && (
          <ul className="confirm-items" tabIndex={0} aria-label="What will be removed">
            {items.map((item) => <li key={item}>{item}</li>)}
          </ul>
        )}
        <div className="confirm-actions">
          <Button variant={confirmVariant === 'primary' ? 'secondary' : 'default'} onClick={onCancel}>{cancelLabel}</Button>
          {alternativeLabel && <Button variant="danger" onClick={onAlternative}>{alternativeLabel}</Button>}
          <Button variant={confirmVariant} onClick={onConfirm}>{confirmLabel}</Button>
        </div>
      </div>
    </div>
  );
};
