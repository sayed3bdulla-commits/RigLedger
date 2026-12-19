import { ActionIcon, Alert, Autocomplete, Button, Checkbox, Group, Modal, Stack, Text, TextInput } from "@mantine/core";
import { IconX } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { projectApi, type Overview, type Project } from "../../api/project";
import { DECIMAL_RE } from "../../components/FormModal";
import { errorMessage, normalizeAmount, trimDecimal } from "../../lib/format";
import type { Section } from "../../section";
import { n, percentText } from "./shared";

/** One partner's line: a partner already known (its name fixed, `partner_id` set) or a new name. */
interface Line { key: string; partner_id?: number; name: string; amount: string; known: boolean; inProject: boolean }

/** The lines a form opens with: every partner of the side, the project's own amounts filled in. */
function startLines(project: Project | null, overview: Overview): Line[] {
  const known: Line[] = overview.partners.map((p) => {
    const mine = project?.partners.find((x) => x.id === p.id);
    return { key: `p${p.id}`, partner_id: p.id, name: p.name, amount: mine ? trimDecimal(mine.contributed_usd) : "", known: true, inProject: !!mine };
  });
  // A partner of the project the side's list doesn't have yet (it can lag behind): kept too.
  for (const x of project?.partners ?? []) {
    if (!known.some((l) => l.partner_id === x.id)) {
      known.push({ key: `p${x.id}`, partner_id: x.id, name: x.name, amount: trimDecimal(x.contributed_usd), known: true, inProject: true });
    }
  }
  return known.length ? known : [{ key: "new-0", name: "", amount: "", known: false, inProject: false }];
}

/** «إضافة مشروع» / «تعديل»: the project's name, what each partner put in (every known partner listed,
 *  «+ شريك» for a new name) and, optionally, its machines. The same rules and messages as the old
 *  projects page; the server works out the percentages from the amounts. */
export function ProjectForm({ opened, project, overview, section, onClose }: {
  opened: boolean; project: Project | null; overview: Overview; section: Section; onClose: () => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [lines, setLines] = useState<Line[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [fresh, setFresh] = useState(1);
  useEffect(() => {
    if (!opened) return;
    setError(null);
    setName(project?.name ?? "");
    setLines(startLines(project, overview));
    const held = project ? [...project.device_ids.map((id) => `device:${id}`), ...project.card_ids.map((id) => `card:${id}`)] : [];
    // A new project takes the one machine waiting for a project, as the old form did.
    const waiting = overview.unassigned.length === 1 ? [`${overview.unassigned[0].kind}:${overview.unassigned[0].id}`] : [];
    setPicked(project ? held : waiting);
    // Only when it opens (or another project is chosen): the overview is read again every minute
    // behind the window, and that must not wipe what is being typed.
  }, [opened, project?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // A known partner counts once it has an amount, or while it is in the project (left empty: it
  // leaves the project, as the server reads a partner left off the list). A new line counts once
  // anything is typed in it.
  const used = lines.filter((l) => (l.known ? l.inProject || l.amount.trim() !== "" : l.name.trim() !== "" || l.amount !== ""));
  // Typed on a phone: Arabic digits, «٫» or a lone comma read as the plain number.
  const amountOf = (l: Line) => normalizeAmount(l.amount);
  const total = used.reduce((sum, l) => sum + n(amountOf(l)), 0);
  const ids = (kind: string) => picked.filter((p) => p.startsWith(`${kind}:`)).map((p) => Number(p.split(":")[1]));
  const knownNames = overview.partners.map((p) => p.name);
  const otherName = (id: number | null) => overview.projects.find((p) => p.id === id)?.name;
  const setLine = (key: string, change: Partial<Line>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...change } : l)));

  const save = useMutation({
    mutationFn: () => projectApi.saveProject(project?.id ?? null, {
      name: name.trim(),
      partners: used.map((l) => ({ partner_id: l.partner_id, name: l.name.trim(), amount_usd: amountOf(l) || "0" })),
      device_ids: ids("device"), card_ids: ids("card"), kind: section,
    }),
    onSuccess: () => {
      // The totals, the percentages, the partners table and the hero all follow the new amounts.
      void qc.invalidateQueries();
      onClose();
    },
    onError: (e) => setError(errorMessage(t, e)),
  });
  const submit = () => {
    if (!name.trim()) return setError(t("project.need_name"));
    if (!used.length || used.some((l) => !l.name.trim())) return setError(t("project.need_names"));
    if (used.some((l) => l.amount && !DECIMAL_RE.test(amountOf(l)))) return setError(t("common.invalid_amount"));
    if (total <= 0) return setError(t("project.need_amount"));
    setError(null);
    return save.mutate();
  };

  return (
    <Modal opened={opened} onClose={onClose} centered size="md" closeButtonProps={{ "aria-label": t("common.close") }} title={t(project ? "project.edit_title" : "project.new_title")}>
      <form onSubmit={(e) => { e.preventDefault(); submit(); }} noValidate>
        <Stack gap="sm">
          {error && <Alert color="bad" variant="light" role="alert">{error}</Alert>}
          <TextInput label={t("project.name")} value={name} maxLength={128} data-autofocus
            placeholder={t(section === "asic" ? "project.name_hint_asic" : "project.name_hint")} onChange={(e) => setName(e.currentTarget.value)} />
          <div role="group" aria-labelledby="ov-form-amounts" className="ov-form-lines">
            <Text id="ov-form-amounts" size="sm" fw={600}>{t("overviewPage.form.amounts")}</Text>
            {lines.map((l) => {
              const share = total > 0 && n(amountOf(l)) > 0 ? percentText((n(amountOf(l)) / total) * 100) : "";
              return (
                <div key={l.key} className="ov-form-line">
                  {l.known ? <span className="ov-form-name" dir="auto">{l.name}</span> : (
                    <Autocomplete aria-label={t("overviewPage.form.new_name")} placeholder={t("overviewPage.form.new_name")} value={l.name}
                      maxLength={128} data={knownNames} onChange={(v) => setLine(l.key, { name: v })} />
                  )}
                  <TextInput aria-label={l.known ? t("overviewPage.form.amount_of", { name: l.name }) : t("project.amount")}
                    value={l.amount} dir="ltr" inputMode="decimal" placeholder="0"
                    onChange={(e) => setLine(l.key, { amount: e.currentTarget.value.trim() })} />
                  <span className="ov-form-share gp-num">{share}</span>
                  {!l.known ? (
                    <ActionIcon variant="subtle" color="gray" aria-label={t("overviewPage.form.remove_line")}
                      onClick={() => setLines((all) => all.filter((x) => x.key !== l.key))}><IconX size={15} /></ActionIcon>
                  ) : <span aria-hidden />}
                </div>
              );
            })}
            <Button variant="subtle" size="xs" w="fit-content"
              onClick={() => { setLines((all) => [...all, { key: `new-${fresh}`, name: "", amount: "", known: false, inProject: false }]); setFresh((x) => x + 1); }}>
              {t("overviewPage.form.add_partner")}
            </Button>
          </div>
          {overview.assignable.length > 0 && (
            <div role="group" aria-labelledby="ov-form-machines" className="ov-form-machines">
              <Text id="ov-form-machines" size="sm" fw={600}>{t("overviewPage.form.machines")}</Text>
              {overview.assignable.map((a) => {
                const key = `${a.kind}:${a.id}`;
                const elsewhere = a.project_id && a.project_id !== project?.id ? otherName(a.project_id) : null;
                return (
                  <Checkbox key={key} label={a.name} checked={picked.includes(key)}
                    description={elsewhere ? t("project.moves_from", { name: elsewhere }) : undefined}
                    onChange={(e) => { const on = e.currentTarget.checked; setPicked((all) => (on ? [...all, key] : all.filter((p) => p !== key))); }} />
                );
              })}
            </div>
          )}
          <Group justify="flex-end" gap="sm" mt="xs">
            <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" loading={save.isPending}>{t("common.save")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
