import { Button, Group, Modal, Stack, Text } from "@mantine/core";
import { IconTrash } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { notesApi } from "../../api/invoiceNotes";
import { sizeText } from "../../components/InvoiceNotes";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

/** «صور الفواتير» (the owner, 2026-12-15: «زر في الاعدادات… اصفي فيه كل الصور وينمسحون»): how many
 *  pictures the invoice notes hold and the space they take, and one button that deletes them all
 *  after a confirmation (and the action password, like every change). The written notes stay. */
export function InvoiceImages() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const used = useQuery({ queryKey: ["invoice-notes-storage"], queryFn: notesApi.storage });
  const clear = useMutation({
    mutationFn: notesApi.clearImages,
    onSuccess: ({ deleted }) => {
      setAsking(false);
      notifications.show({ message: t("inv_images.done", { n: deleted }) });
      void qc.invalidateQueries({ queryKey: ["invoice-notes-storage"] });
      void qc.invalidateQueries({ queryKey: ["invoice-note"] });
    },
  });
  const n = used.data?.images ?? 0;

  return (
    <Panel title={t("inv_images.title")} hint={t("inv_images.hint")}
      actions={used.data && (
        <Button size="xs" leftSection={<IconTrash size={16} />} color="bad" variant="light" disabled={n === 0} onClick={() => setAsking(true)}>
          {t("inv_images.clear")}
        </Button>
      )}>
      <ErrorAlert error={used.error} />
      {used.data && (
        <Text size="sm" fw={600}>
          {n > 0 ? t("inv_images.used", { n, notes: used.data.notes, size: sizeText(used.data.bytes, lang) }) : t("inv_images.none")}
        </Text>
      )}
      <Modal opened={asking} onClose={() => setAsking(false)} title={t("inv_images.confirm_title")} centered>
        <Stack gap="sm">
          <ErrorAlert error={clear.error} />
          <Text size="sm">{t("inv_images.confirm_body", { n })}</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAsking(false)}>{t("common.cancel")}</Button>
            <Button color="bad" loading={clear.isPending} onClick={() => clear.mutate()}>{t("inv_images.clear")}</Button>
          </Group>
        </Stack>
      </Modal>
    </Panel>
  );
}
