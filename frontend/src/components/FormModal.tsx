import { Alert, Button, Group, Modal, Stack } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { errorMessage, todayInPanel } from "../lib/format";

/** Modal with a form, server error area and Save/Cancel buttons. */
export function FormModal({ title, opened, onClose, onSubmit, error, busy, children, size, submitLabel, cancelLabel }: {
  title: string; opened: boolean; onClose: () => void; onSubmit: () => void;
  error: string | null; busy: boolean; children: ReactNode; size?: string;
  /** What the button does when it isn't saving. */
  submitLabel?: string;
  /** What leaving does, when "Cancel" would be unclear (e.g. a dialog that itself cancels something). */
  cancelLabel?: string;
}) {
  const { t } = useTranslation();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit();
  };
  return (
    <Modal opened={opened} onClose={onClose} title={title} centered size={size}>
      <form onSubmit={submit} noValidate aria-label={title}>
        <Stack gap="sm">
          {error && <Alert color="bad" variant="light" role="alert">{error}</Alert>}
          {children}
          <Group justify="flex-end" mt="xs">
            <Button variant="default" onClick={onClose}>{cancelLabel ?? t("common.cancel")}</Button>
            <Button type="submit" loading={busy}>{submitLabel ?? t("common.save")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** One mutation with error state; invalidates `invalidate` query prefix on success. */
export function useSave<T>(fn: () => Promise<T>, invalidate: string, onDone: (result: T) => void) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: fn,
    onSuccess: (result) => {
      void qc.invalidateQueries({ queryKey: [invalidate] });
      setError(null);
      notifications.show({ message: t("common.saved") });
      onDone(result);
    },
    onError: (err) => setError(errorMessage(t, err)),
  });
  return { save: () => m.mutate(), busy: m.isPending, error, setError };
}

/** Today in the panel's time zone (not the viewer's clock): date fields start on it and stop at it. */
export const today = () => todayInPanel();
/** Non-negative decimal with up to 8 fraction digits (sent to the API as a string). Check the typed text
 *  after `normalizeAmount` (lib/format), which turns Arabic digits and a decimal comma into this form. */
export const DECIMAL_RE = /^\d{1,12}(\.\d{1,8})?$/;
export const optional = (v: string) => (v.trim() === "" ? undefined : v.trim());
