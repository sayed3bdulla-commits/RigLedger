import { ActionIcon, Alert, Anchor, Button, FileButton, Group, Loader, Modal, Text, Textarea } from "@mantine/core";
import { IconChevronLeft, IconChevronRight, IconNotes, IconPencil, IconPhotoPlus, IconX } from "@tabler/icons-react";
import type { TFunction } from "i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ClipboardEvent, type DragEvent, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, withOnePassword } from "../api/client";
import { notesApi, type NoteImage, type NoteKey } from "../api/invoiceNotes";
import { useAuth } from "../auth/AuthProvider";
import type { Language } from "../i18n";
import { errorMessage } from "../lib/format";
import { shrinkImage } from "../lib/shrinkImage";
import { formatNumber } from "../lib/figures";
import { ConfirmModal } from "./ConfirmModal";

/** As the server: at most this many pictures on one invoice, and this many characters. */
export const MAX_IMAGES = 12;
const TEXT_MAX = 2000;
const OWN_CODES = new Set(["image_too_large", "not_an_image", "too_many_images"]);

/** "180 KB", "2.4 MB". */
export function sizeText(bytes: number, lang: Language): string {
  if (bytes < 1024 * 1024) return `${formatNumber(String(Math.max(1, Math.round(bytes / 1024))), lang, 0)} KB`;
  return `${formatNumber(String(bytes / 1024 / 1024), lang, 1)} MB`;
}

function noteError(t: TFunction, err: unknown): string {
  const code = err instanceof ApiError ? err.code : err instanceof Error ? err.message : "";
  return OWN_CODES.has(code) ? t(`inv_notes.err_${code}`, { max: MAX_IMAGES }) : errorMessage(t, err);
}

const noteQueryKey = (k: NoteKey) => ["invoice-note", k.kind, k.partnerId, k.month] as const;

/** The pictures, big: one at a time, with the previous and next (arrows and keys, mirrored in Arabic). */
function Viewer({ images, index, onIndex }: { images: NoteImage[]; index: number | null; onIndex: (i: number | null) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const rtl = lang === "ar";
  const total = images.length;
  const shown = index === null ? null : images[Math.min(index, total - 1)];
  const step = (by: number) => index !== null && onIndex((index + by + total) % total);
  const Back = rtl ? IconChevronRight : IconChevronLeft;
  const Forward = rtl ? IconChevronLeft : IconChevronRight;

  return (
    <Modal opened={shown !== null && shown !== undefined} onClose={() => onIndex(null)} size="auto" centered zIndex={400}
      title={index !== null ? t("inv_notes.picture_of", { n: index + 1, total }) : ""}
      onKeyDown={(e) => {
        if (e.key === "ArrowRight") step(rtl ? -1 : 1);
        if (e.key === "ArrowLeft") step(rtl ? 1 : -1);
      }}>
      {shown && (
        <>
          <div className="inv-viewer">
            {total > 1 && <ActionIcon variant="default" radius="xl" size="lg" className="inv-viewer-prev" aria-label={t("inv_notes.prev")} onClick={() => step(-1)}><Back size={18} /></ActionIcon>}
            <img src={notesApi.imageUrl(shown.id, "full")} alt={t("inv_notes.picture_of", { n: (index ?? 0) + 1, total })} width={shown.width} height={shown.height} />
            {total > 1 && <ActionIcon variant="default" radius="xl" size="lg" className="inv-viewer-next" aria-label={t("inv_notes.next")} onClick={() => step(1)}><Forward size={18} /></ActionIcon>}
          </div>
          <Group justify="space-between" mt="xs">
            <Text size="xs" c="dimmed" dir="ltr">{shown.width}×{shown.height} · {sizeText(shown.bytes, lang)}</Text>
            <Anchor size="sm" href={notesApi.imageUrl(shown.id, "full")} target="_blank" rel="noreferrer">{t("inv_notes.open_full")}</Anchor>
          </Group>
        </>
      )}
    </Modal>
  );
}

/** «ملاحظة ومرفقات» on a partner's month invoice (the owner, 2026-12-15): why the figures are what
 *  they are, in words, and pictures as small thumbnails that open big. The owner writes and adds
 *  pictures right here (picked, pasted or dropped); each picture is made small before it is sent and
 *  again by the server. Whoever sees the invoice sees the note; it is in the PDF too. */
/** `onViewing` tells the invoice a picture is open big: Mantine closes every open window on Escape,
 *  so the invoice stops listening for it until the picture is closed. */
export function InvoiceNotes({ noteKey, editing, onEditing, onViewing }: {
  noteKey: NoteKey; editing: boolean; onEditing: (on: boolean) => void; onViewing?: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const manage = useAuth().can("manage_partners");
  const qc = useQueryClient();
  const key = noteQueryKey(noteKey);
  const note = useQuery({ queryKey: key, queryFn: () => notesApi.get(noteKey) });
  const [draft, setDraft] = useState("");
  const [uploading, setUploading] = useState(0);
  const [problem, setProblem] = useState<string | null>(null);
  const [viewing, setViewing] = useState<number | null>(null);
  const [dropping, setDropping] = useState(false);
  // The picture about to be deleted, asked about first: a deleted picture can't be brought back.
  const [deleting, setDeleting] = useState<{ id: number; n: number } | null>(null);
  const box = useRef<HTMLElement>(null);
  const images = note.data?.images ?? [];
  const text = note.data?.text ?? "";
  useEffect(() => { onViewing?.(viewing !== null); }, [viewing, onViewing]);

  useEffect(() => {
    if (!editing) return;
    setDraft(text);
    setProblem(null);
    box.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the words as they were when editing began
  }, [editing]);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: key });
    void qc.invalidateQueries({ queryKey: ["invoice-notes-storage"] });
  };
  const save = useMutation({
    mutationFn: () => notesApi.setText(noteKey, draft),
    onSuccess: (data) => { qc.setQueryData(key, data); onEditing(false); },
    onError: (err) => setProblem(noteError(t, err)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => notesApi.removeImage(id),
    onSuccess: () => { setDeleting(null); refresh(); },
    onError: (err) => { setDeleting(null); setProblem(noteError(t, err)); },
  });

  const add = async (files: File[]) => {
    const pictures = files.filter((f) => f.type.startsWith("image/"));
    if (pictures.length === 0) return;
    const room = MAX_IMAGES - images.length;
    setProblem(pictures.length > room ? t("inv_notes.err_too_many_images", { max: MAX_IMAGES }) : null);
    const taken = pictures.slice(0, Math.max(room, 0));
    if (taken.length === 0) return;
    setUploading(taken.length);
    // One action password for all of them, asked at most once.
    const results = await withOnePassword(taken.map((file) => async () => {
      try {
        await notesApi.addImage(noteKey, await shrinkImage(file));
      } finally {
        setUploading((n) => Math.max(n - 1, 0));
      }
    }));
    setUploading(0);
    const failed = results.find((r) => !r.ok);
    if (failed && !failed.ok) setProblem(noteError(t, failed.error));
    refresh();
  };
  const onPaste = (e: ClipboardEvent) => {
    if (!editing) return;
    const files = Array.from(e.clipboardData?.files ?? []).filter((f) => f.type.startsWith("image/"));
    if (files.length) { e.preventDefault(); void add(files); }
  };
  const onDrop = (e: DragEvent) => {
    if (!editing) return;
    e.preventDefault();
    setDropping(false);
    void add(Array.from(e.dataTransfer?.files ?? []));
  };

  if (!editing && !text && images.length === 0) return null;

  return (
    <section ref={box} className="inv-notes" aria-label={t("inv_notes.title")} data-editing={editing || undefined} data-dropping={dropping || undefined}
      onPaste={onPaste} onDrop={onDrop}
      onDragOver={(e) => { if (editing) { e.preventDefault(); setDropping(true); } }} onDragLeave={() => setDropping(false)}>
      <header className="inv-notes-head">
        <h3 className="gp-ringcard-title"><IconNotes size={16} aria-hidden /> {t("inv_notes.title")}</h3>
        {manage && !editing && (
          <ActionIcon variant="subtle" size="sm" aria-label={t("inv_notes.edit")} onClick={() => onEditing(true)}><IconPencil size={15} /></ActionIcon>
        )}
      </header>

      {problem && <Alert color="bad" variant="light" role="alert" py={6}>{problem}</Alert>}
      {editing ? (
        <Textarea aria-label={t("inv_notes.label")} placeholder={t("inv_notes.placeholder")} value={draft} dir="auto"
          onChange={(e) => setDraft(e.currentTarget.value)} autosize minRows={2} maxRows={8} maxLength={TEXT_MAX} data-autofocus />
      ) : text ? (
        <p className="inv-notes-text" dir="auto">{text}</p>
      ) : null}

      {(images.length > 0 || editing) && (
        <div className="inv-notes-strip">
          {images.map((img, i) => (
            <div key={img.id} className="inv-thumb">
              <button type="button" className="inv-thumb-open" onClick={() => setViewing(i)} aria-label={t("inv_notes.open", { n: i + 1 })}>
                <img src={notesApi.imageUrl(img.id)} alt="" loading="lazy" width={76} height={76} />
              </button>
              {editing && (
                <ActionIcon className="inv-thumb-x" size={24} radius="xl" color="bad" variant="filled" loading={remove.isPending && remove.variables === img.id}
                  aria-label={t("inv_notes.remove", { n: i + 1 })} onClick={() => setDeleting({ id: img.id, n: i + 1 })}><IconX size={12} /></ActionIcon>
              )}
            </div>
          ))}
          {Array.from({ length: uploading }, (_, i) => (
            <div key={`up${i}`} className="inv-thumb inv-thumb-wait" role="status" aria-label={t("inv_notes.uploading")}><Loader size="xs" /></div>
          ))}
          {editing && images.length + uploading < MAX_IMAGES && (
            <FileButton onChange={(files) => void add(files)} accept="image/*" multiple>
              {(props) => (
                <button type="button" {...props} className="inv-thumb inv-thumb-add">
                  <IconPhotoPlus size={20} aria-hidden /><span>{t("inv_notes.add")}</span>
                </button>
              )}
            </FileButton>
          )}
        </div>
      )}

      {editing && (
        <Group justify="space-between" align="flex-end" gap="xs" wrap="wrap">
          <Text size="xs" c="dimmed" maw={520}>{t("inv_notes.hint")} · {t("inv_notes.count", { n: images.length, max: MAX_IMAGES })}</Text>
          <Group gap="xs">
            <Button variant="default" size="xs" onClick={() => onEditing(false)}>{draft.trim() === text.trim() ? t("common.close") : t("common.cancel")}</Button>
            <Button size="xs" loading={save.isPending} disabled={draft.trim() === text.trim()} onClick={() => save.mutate()}>{t("inv_notes.save")}</Button>
          </Group>
        </Group>
      )}

      <Viewer images={images} index={viewing} onIndex={setViewing} />
      <ConfirmModal opened={deleting !== null} zIndex={400} onClose={() => setDeleting(null)} busy={remove.isPending}
        title={t("inv_notes.remove_title", { n: deleting?.n ?? 0 })} body={t("inv_notes.remove_body")}
        confirmLabel={t("inv_notes.remove_yes")} onConfirm={() => { if (deleting) remove.mutate(deleting.id); }} />
    </section>
  );
}
