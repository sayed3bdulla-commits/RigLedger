import { Button, Group, Modal, Stack, Text } from "@mantine/core";
import { useTranslation } from "react-i18next";

/** "Are you sure?" before something that can't be taken back: what will happen, in words, and a
 *  button that names the action (never a bare "OK"). Cancel is the safe default. */
export function ConfirmModal({ opened, title, body, confirmLabel, onConfirm, onClose, busy, zIndex }: {
  opened: boolean; title: string; body: string; confirmLabel: string;
  onConfirm: () => void; onClose: () => void; busy?: boolean; zIndex?: number;
}) {
  const { t } = useTranslation();
  return (
    <Modal opened={opened} onClose={onClose} title={title} centered zIndex={zIndex}>
      <Stack gap="md">
        <Text size="sm">{body}</Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose} data-autofocus>{t("common.cancel")}</Button>
          <Button color="bad" loading={busy} onClick={onConfirm}>{confirmLabel}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
