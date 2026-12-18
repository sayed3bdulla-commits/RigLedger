import { Alert, Button, Group, Modal, Stack, Text } from "@mantine/core";
import { IconArrowBackUp } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../../api/client";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatDateTime, formatMoney } from "../../lib/format";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

/** One audit row of the last action, and a few figures to say what it was. */
export interface UndoStep {
  id: number; action: string; entity_type: string; entity_id: string | null; what: string; supported: boolean;
  detail: { amount_usd: string | null; day: string | null; text: string | null; who?: string | null };
}
export interface LastAction { key: string; at: string; user: string | null; steps: UndoStep[]; supported: boolean; refused: string | null }

const undoApi = {
  last: () => api<{ last: LastAction | null }>("/api/undo/last"),
  undo: (key: string) => api<{ undone: LastAction; last: LastAction | null }>("/api/undo", { method: "POST", body: { key } }),
};

/** «التراجع عن آخر عملية»: the last change anyone made (one request: a payment spread over
 *  projects is one action), what it was, and a button that undoes it through the same way back
 *  as doing the reverse by hand. The action password is asked like for every change; afterwards
 *  the action before it is shown, so it can be undone too. */
export function UndoLast() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const q = useQuery({ queryKey: ["undo", "last"], queryFn: undoApi.last, refetchInterval: 30_000 });
  const last = q.data?.last ?? null;
  const run = useMutation({
    mutationFn: () => undoApi.undo(last!.key),
    onSuccess: () => {
      setAsking(false);
      notifications.show({ message: t("undo.done") });
      void qc.invalidateQueries();
    },
  });

  const stepText = (s: UndoStep) => {
    const known = i18n.exists(`undo.what.${s.action}_${s.entity_type}`);
    const head = known ? t(`undo.what.${s.action}_${s.entity_type}`) : t("undo.what.other", { what: s.what });
    const bits = [s.detail.who, s.detail.amount_usd ? formatMoney(s.detail.amount_usd, lang) : null, s.detail.day, s.detail.text]
      .filter((x): x is string => !!x);
    return bits.length ? `${head}: ${bits.join(" · ")}` : head;
  };
  // A payment spread over projects writes one row per project: one line per kind is enough.
  const lines = last ? [...new Map(last.steps.map((s) => [`${s.action}:${s.entity_type}:${s.detail.who ?? ""}`, s])).values()] : [];

  return (
    <Panel title={t("undo.title")} hint={t("undo.hint")} className="undo-last">
      <ErrorAlert error={q.error} />
      {q.data && !last && <Text size="sm">{t("undo.nothing")}</Text>}
      {last && (
        <Stack gap="xs" align="flex-start">
          <Text size="sm" c="dimmed">{t("undo.when", { at: formatDateTime(last.at, lang), user: last.user ?? "—" })}</Text>
          <ul>{lines.map((s) => <li key={s.id}>{stepText(s)}</li>)}</ul>
          {last.supported ? (
            <Button leftSection={<IconArrowBackUp size={16} />} color="bad" variant="light" onClick={() => setAsking(true)}>{t("undo.button")}</Button>
          ) : (
            <Alert color="warn" variant="light">{t("undo.refused")}</Alert>
          )}
        </Stack>
      )}
      <Modal opened={asking && !!last} onClose={() => setAsking(false)} title={t("undo.confirm_title")} centered>
        <Stack gap="sm">
          <ErrorAlert error={run.error} />
          <Text size="sm">{t("undo.confirm_body")}</Text>
          <ul className="undo-list">{lines.map((s) => <li key={s.id}>{stepText(s)}</li>)}</ul>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAsking(false)}>{t("common.cancel")}</Button>
            <Button color="bad" loading={run.isPending} onClick={() => run.mutate()}>{t("undo.button")}</Button>
          </Group>
        </Stack>
      </Modal>
    </Panel>
  );
}
