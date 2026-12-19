import { ActionIcon, Alert, Button, CloseButton, Group, Text, TextInput, Tooltip } from "@mantine/core";
import { IconPencil } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { withOnePassword } from "../api/client";
import { ConfirmModal } from "../components/ConfirmModal";
import { errorMessage } from "../lib/format";

/** One change waiting to be saved: what it is, from what to what, and the call that makes it. */
export interface StagedEdit {
  key: string;
  label: string;
  before: string;
  after: string;
  save: () => Promise<unknown>;
  /** The value as typed, to open the field with it again. */
  raw?: string;
  error?: string;
}

interface EditSession {
  /** The page's figures can be changed in place (the owner turned it on). */
  editing: boolean;
  setEditing: (on: boolean) => void;
  staged: StagedEdit[];
  /** Adds a change to the list, or replaces the one already there for the same thing. */
  stage: (edit: StagedEdit) => void;
  unstage: (key: string) => void;
  find: (key: string) => StagedEdit | undefined;
}

const NONE: EditSession = {
  editing: false, setEditing: () => undefined, staged: [], stage: () => undefined, unstage: () => undefined, find: () => undefined,
};
const Ctx = createContext<EditSession>(NONE);

export const useEdits = () => useContext(Ctx);

/** The owner, 2026-12-13: «خلني اولا احدد التعديلات الي اريدها وبعدين مرة واحدة تنحفظ التعديلات واكتب كلمة
 * السر». Changes are gathered here and saved together, under one action password, then everything is
 * read again so every page shows the figures worked out with them. */
export function EditSessionProvider({ children }: { children: ReactNode }) {
  const [editing, setEditingState] = useState(false);
  const [staged, setStaged] = useState<StagedEdit[]>([]);
  const stage = useCallback((edit: StagedEdit) => {
    setStaged((list) => [...list.filter((e) => e.key !== edit.key), edit]);
  }, []);
  const unstage = useCallback((key: string) => setStaged((list) => list.filter((e) => e.key !== key)), []);
  const setEditing = useCallback((on: boolean) => setEditingState(on), []);
  const value = useMemo<EditSession>(() => ({
    editing, setEditing, staged, stage, unstage, find: (key) => staged.find((e) => e.key === key),
  }), [editing, setEditing, staged, stage, unstage]);
  return (
    <Ctx.Provider value={value}>
      {children}
      <EditBar staged={staged} setStaged={setStaged} editing={editing} setEditing={setEditing} unstage={unstage} />
    </Ctx.Provider>
  );
}

/** The header's switch into edit mode, for whoever may change figures. */
export function EditToggle() {
  const { t } = useTranslation();
  const { editing, setEditing } = useEdits();
  return (
    <Tooltip label={t(editing ? "edits.toggle_off" : "edits.toggle_on")} withArrow>
      <ActionIcon variant={editing ? "filled" : "subtle"} color={editing ? "accent" : "gray"} size="lg" radius="md"
        aria-pressed={editing} aria-label={t("edits.toggle")} onClick={() => setEditing(!editing)}>
        <IconPencil size={18} stroke={1.7} />
      </ActionIcon>
    </Tooltip>
  );
}

function EditBar({ staged, setStaged, editing, setEditing, unstage }: {
  staged: StagedEdit[]; setStaged: (fn: (list: StagedEdit[]) => StagedEdit[]) => void;
  editing: boolean; setEditing: (on: boolean) => void; unstage: (key: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<number | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const shown = editing || staged.length > 0 || saved !== null;
  // The bar is fixed at the foot of the screen: the page gets room under its last panel while it shows.
  useEffect(() => {
    if (!shown) return;
    document.body.setAttribute("data-edit-bar", "");
    return () => document.body.removeAttribute("data-edit-bar");
  }, [shown]);
  if (!shown) return null;
  // Before → after in reading order: the arrow points the way the line is read.
  const arrow = i18n.dir() === "rtl" ? "←" : "→";
  const saveAll = async () => {
    setBusy(true);
    setSaved(null);
    const list = staged;
    const results = await withOnePassword(list.map((e) => e.save));
    const failed = new Map<string, string>();
    results.forEach((r, i) => { if (!r.ok) failed.set(list[i].key, errorMessage(t, r.error)); });
    // Not reached (the password was cancelled): kept as they were, with no error.
    const left = list.slice(results.length);
    setStaged(() => [...list.filter((e) => failed.has(e.key)).map((e) => ({ ...e, error: failed.get(e.key) })), ...left]);
    const done = results.filter((r) => r.ok).length;
    setBusy(false);
    if (done > 0) {
      setSaved(done);
      // Everything is worked out again on the server; every page reads its figures afresh.
      await qc.invalidateQueries();
    }
  };
  return (
    <aside className="edit-bar" role="region" aria-label={t("edits.bar")}>
      <div className="edit-bar-head" aria-live="polite">
        <b>{staged.length > 0 ? t("edits.waiting", { count: staged.length }) : t("edits.mode_on")}</b>
        {staged.length === 0 && <Text span size="sm" c="dimmed">{saved !== null ? t("edits.saved", { count: saved }) : t("edits.how")}</Text>}
      </div>
      {staged.length > 0 && (
        <ul className="edit-bar-list">
          {staged.map((e) => (
            <li key={e.key} data-error={e.error ? "" : undefined}>
              <span className="edit-bar-label">{e.label}</span>
              <span className="gp-num edit-bar-change" dir={i18n.dir()}><s><bdi>{e.before}</bdi></s> <span aria-hidden>{arrow}</span> <b><bdi>{e.after}</bdi></b></span>
              {e.error && <small className="edit-bar-error">{e.error}</small>}
              <CloseButton size="sm" aria-label={t("edits.remove", { label: e.label })} onClick={() => unstage(e.key)} disabled={busy} />
            </li>
          ))}
        </ul>
      )}
      <Group gap="xs" justify="flex-end" wrap="nowrap">
        {staged.length > 0 && <Button size="compact-sm" variant="subtle" color="gray" disabled={busy} onClick={() => setDiscarding(true)}>{t("edits.discard")}</Button>}
        {staged.length === 0 && <Button size="compact-sm" variant="default" onClick={() => { setSaved(null); setEditing(false); }}>{t("edits.done")}</Button>}
        {staged.length > 0 && <Button size="compact-sm" loading={busy} onClick={() => void saveAll()}>{t("edits.save_all", { count: staged.length })}</Button>}
      </Group>
      <ConfirmModal opened={discarding} onClose={() => setDiscarding(false)} title={t("edits.discard_title")}
        body={t("edits.discard_body")} confirmLabel={t("edits.discard_yes")}
        onConfirm={() => { setStaged(() => []); setDiscarding(false); }} />
    </aside>
  );
}

/** A figure that can be changed in place while edit mode is on: pressing it opens a small field, and
 * the new value joins the list of changes to save. Outside edit mode it is just the figure. */
export function Editable({ id, label, value, before, children, suffix, check, save, describe, width = 150 }: {
  /** One per thing changed: a second change of it replaces the first. */
  id: string;
  label: string;
  /** What the field starts with. */
  value: string;
  /** How the current value reads in the list of changes. */
  before: string;
  children: ReactNode;
  suffix?: string;
  check?: (v: string) => boolean;
  save: (v: string) => () => Promise<unknown>;
  /** How the new value reads, in the list and in place of the figure. */
  describe?: (v: string) => string;
  width?: number;
}) {
  const { t } = useTranslation();
  const { editing, stage, find, unstage } = useEdits();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const pending = find(id);
  if (!editing && !pending) return <>{children}</>;
  const good = (v: string) => v.trim() !== "" && (check ? check(v.trim()) : true);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const v = draft.trim();
    if (!good(v)) return;
    if (v === value) unstage(id);
    else stage({ key: id, label, before, after: describe ? describe(v) : v, raw: v, save: save(v) });
    setOpen(false);
  };
  if (open) {
    // A small field in place of the figure: no window over the page.
    return (
      <form onSubmit={submit} className="editable-form" aria-label={t("edits.edit", { label })}
        onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
        <TextInput size="xs" aria-label={label} value={draft} dir="ltr" inputMode="decimal" w={width} autoFocus
          rightSection={suffix ? <Text size="xs" c="dimmed">{suffix}</Text> : undefined} rightSectionWidth={suffix ? 48 : undefined}
          error={draft && !good(draft) ? t("edits.bad") : undefined} onChange={(e) => setDraft(e.currentTarget.value)} />
        <Button size="compact-sm" type="submit" disabled={!good(draft)}>{t("edits.add")}</Button>
        {pending && <Button size="compact-sm" variant="subtle" color="gray" onClick={() => { unstage(id); setOpen(false); }}>{t("edits.undo_one")}</Button>}
        <CloseButton size="sm" aria-label={t("common.cancel")} onClick={() => setOpen(false)} />
        {pending?.error && <Alert color="bad" variant="light" p={6} w="100%">{pending.error}</Alert>}
      </form>
    );
  }
  return (
    <button type="button" className="editable" data-staged={pending ? "" : undefined} disabled={!editing}
      aria-label={t("edits.edit", { label })} title={pending ? t("edits.was", { value: before }) : undefined}
      onClick={() => { setDraft(pending?.raw ?? value); setOpen(true); }}>
      {pending ? <span className="gp-num">{pending.after}</span> : children}
      {editing && <IconPencil size={12} className="editable-mark" aria-hidden />}
    </button>
  );
}

