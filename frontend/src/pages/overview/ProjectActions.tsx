import { Button, Group, Modal, Select, Stack, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconRestore } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { projectApi, type Project } from "../../api/project";
import { today } from "../../components/FormModal";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import type { Language } from "../../i18n";
import { formatDay, formatMoney, listText } from "../../lib/format";

/** What happens to a project from the capital list's menu (the owner, 2026-12-18): archived, it leaves
 *  this list and every current figure but stays saved and can come back; deleted, it is gone for good,
 *  yet what it earned and what it owes stay until paid. Both ask first; the server asks for the
 *  action password and refuses, with its reason, what it can't do. */
export type ProjectAction = "archive" | "delete";

export function ProjectChange({ project, action, onClose }: { project: Project | null; action: ProjectAction; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const change = useMutation({
    mutationFn: (id: number): Promise<{ project_id: number; removed?: "deleted" | "marked" }> => (action === "archive" ? projectApi.archiveProject(id) : projectApi.deleteProject(id)),
    onSuccess: (result) => {
      void qc.invalidateQueries();
      const marked = result?.removed === "marked";
      notifications.show({ message: t(action === "archive" ? "overviewPage.capital.archived" : marked ? "overviewPage.capital.deleted_marked" : "overviewPage.capital.deleted") });
      onClose();
    },
  });
  useEffect(() => { change.reset(); }, [project?.id, action]); // eslint-disable-line react-hooks/exhaustive-deps
  const key = action === "archive" ? "archive" : "delete";
  return (
    <Modal opened={project !== null} onClose={onClose} centered size="md" closeButtonProps={{ "aria-label": t("common.close") }}
      title={project ? t(`overviewPage.capital.${key}_title`, { name: project.name }) : ""}>
      <Stack gap="md">
        <ErrorAlert error={change.error} />
        <ul className="ov-consequences">
          {(t(`overviewPage.capital.${key}_points`, { returnObjects: true }) as string[]).map((line) => <li key={line}>{line}</li>)}
        </ul>
        <Group justify="flex-end" gap="sm">
          <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
          <Button color={action === "delete" ? "bad" : undefined} loading={change.isPending} onClick={() => project && change.mutate(project.id)}>
            {t(`overviewPage.capital.${key}_confirm`)}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** «المؤرشفة»: the side's archived projects, each brought back with one click by those who manage. */
export function ArchivedProjects({ opened, projects, manage, onClose }: { opened: boolean; projects: Project[]; manage: boolean; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  const restore = useMutation({
    mutationFn: (id: number) => projectApi.restoreProject(id),
    onSuccess: () => { void qc.invalidateQueries(); notifications.show({ message: t("overviewPage.capital.restored") }); },
  });
  return (
    <Modal opened={opened} onClose={onClose} centered size="lg" closeButtonProps={{ "aria-label": t("common.close") }}
      title={t("overviewPage.capital.archived_title")}>
      <Stack gap="sm">
        <ErrorAlert error={restore.error} />
        {projects.length === 0 ? <Text size="sm" c="dimmed">{t("overviewPage.capital.archived_none")}</Text> : (
          <ul className="ov-archived" aria-label={t("overviewPage.capital.archived_title")}>
            {projects.map((p) => (
              <li key={p.id}>
                <span className="ov-archived-name">
                  <b dir="auto">
                    {p.name}
                    {p.deleted_at && <span className="ov-deleted-tag">{t("overviewPage.capital.deleted_tag")}</span>}
                  </b>
                  {!!p.archived_cards?.length && <small className="ov-archived-cards" dir="auto">{listText(p.archived_cards.map((c) => c.name), lang)}</small>}
                  <small className="gp-hint">
                    {p.deleted_at ? t("overviewPage.capital.deleted_owing")
                      : p.archived_at ? t("overviewPage.capital.archived_on", { day: formatDay(p.archived_at, lang) }) : null}
                  </small>
                </span>
                <span className="gp-num" dir="ltr">{formatMoney(p.capital_usd, lang)}</span>
                {manage && !p.deleted_at ? (
                  <Button size="compact-sm" variant="default" leftSection={<IconRestore size={14} aria-hidden />}
                    loading={restore.isPending && restore.variables === p.id}
                    aria-label={t("overviewPage.capital.restore_of", { name: p.name })} onClick={() => restore.mutate(p.id)}>
                    {t("overviewPage.capital.restore")}
                  </Button>
                ) : <span aria-hidden />}
              </li>
            ))}
          </ul>
        )}
      </Stack>
    </Modal>
  );
}

/** Moving one of a project's machines to another project from a day the owner picks: what it earned
 *  before that day stays with the project it was in. */
export function MoveMachine({ project, projects, onClose }: { project: Project | null; projects: Project[]; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const rigs = project?.rigs ?? [];
  const others = projects.filter((p) => p.id !== project?.id);
  const [rig, setRig] = useState<string | null>(null);
  const [target, setTarget] = useState<string | null>(null);
  const [day, setDay] = useState(today());
  const move = useMutation({
    mutationFn: () => projectApi.moveDevice(Number(target), Number(rig), day),
    onSuccess: () => {
      void qc.invalidateQueries();
      notifications.show({ message: t("common.saved") });
      onClose();
    },
  });
  useEffect(() => {
    if (!project) return;
    setRig(rigs.length === 1 ? String(rigs[0].id) : null);
    setTarget(others.length === 1 ? String(others[0].id) : null);
    setDay(today());
    move.reset();
  }, [project?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const to = others.find((p) => String(p.id) === target);
  const ready = !!rig && !!target && !!day;
  return (
    <Modal opened={project !== null} onClose={onClose} centered closeButtonProps={{ "aria-label": t("common.close") }}
      title={project ? t("overviewPage.move.title", { name: project.name }) : ""}>
      <form onSubmit={(e) => { e.preventDefault(); if (ready) move.mutate(); }}>
        <Stack gap="sm">
          <ErrorAlert error={move.error} />
          <Select label={t("overviewPage.move.machine")} data={rigs.map((r) => ({ value: String(r.id), label: r.name }))}
            value={rig} onChange={setRig} allowDeselect={false} required />
          <Select label={t("project.move_to")} data={others.map((p) => ({ value: String(p.id), label: p.name }))}
            value={target} onChange={setTarget} allowDeselect={false} required />
          <TextInput type="date" label={t("project.move_from")} value={day} max={today()} dir="ltr" required
            onChange={(e) => setDay(e.currentTarget.value)} />
          {project && to && day && <Text size="sm" c="dimmed">{t("project.move_explain", { from: project.name, to: to.name, day })}</Text>}
          <Group justify="flex-end" gap="sm">
            <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" loading={move.isPending} disabled={!ready}>{t("project.move_confirm")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
