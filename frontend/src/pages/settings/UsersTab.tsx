import { Badge, Button, Group, Loader, Modal, PasswordInput, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../../api/client";
import { partnersApi } from "../../api/partners";
import type { Role, User } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { FormModal, useSave } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatDateTime } from "../../lib/format";
import { MIN_PASSWORD } from "../../lib/panel";
import { ConfirmModal } from "../../components/ConfirmModal";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

const USERS_KEY = ["users"] as const;

/** «المستخدمون» (admins see the list; only the owner changes it, as the server enforces): the accounts, a partner's own account, any other account, a new password
 *  for someone, and stopping or starting an account (never the one signed in, never the owner's by
 *  someone else). What the users page and the old settings page each held, in one table. */
export function UsersTab() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { me } = useAuth();
  const owner = !!me?.user.is_owner;
  const qc = useQueryClient();
  const [adding, setAdding] = useState<"partner" | "user" | null>(null);
  const [resetting, setResetting] = useState<User | null>(null);
  // Stopping an account signs the person out at once: said before it is done.
  const [stopping, setStopping] = useState<User | null>(null);
  const { data, isPending, error } = useQuery({ queryKey: USERS_KEY, queryFn: () => api<User[]>("/api/users") });
  const toggle = useMutation({
    mutationFn: (u: User) => api<User>(`/api/users/${u.id}`, { method: "PATCH", body: { is_active: !u.is_active } }),
    onSuccess: () => { setStopping(null); void qc.invalidateQueries({ queryKey: USERS_KEY }); },
    onError: () => setStopping(null),
  });

  return (
    <div className="settings-body">
      <Panel title={t("users.title")} actions={owner ? <div className="settings-users-actions">
        <Button size="xs" onClick={() => setAdding("partner")}>{t("users.add_partner")}</Button>
        <Button size="xs" variant="default" onClick={() => setAdding("user")}>{t("settings.add_user")}</Button>
      </div> : undefined}>
        {!owner && <Text size="sm" c="dimmed" mb="sm">{t("users.owner_only")}</Text>}
        {isPending && <Loader size="sm" />}
        <ErrorAlert error={error ?? toggle.error} />
        {data && (
          <Table.ScrollContainer minWidth={720}>
            <Table verticalSpacing="sm" highlightOnHover aria-label={t("users.title")}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("users.username")}</Table.Th>
                  <Table.Th>{t("users.name")}</Table.Th>
                  <Table.Th>{t("users.role")}</Table.Th>
                  <Table.Th>{t("users.status")}</Table.Th>
                  <Table.Th>{t("users.last_login")}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.map((u) => (
                  <Table.Tr key={u.id}>
                    <Table.Td dir="ltr" style={{ textAlign: "start" }}>{u.username}</Table.Td>
                    <Table.Td>{u.display_name}</Table.Td>
                    <Table.Td>{u.is_owner ? t("users.owner") : t(`roles.${u.role}`)}</Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={u.is_active ? "good" : "gray"}>
                        {u.is_active ? t("users.active") : t("users.inactive")}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{u.last_login_at ? formatDateTime(u.last_login_at, lang) : t("users.never")}</Text>
                    </Table.Td>
                    <Table.Td>
                      {owner && u.id !== me?.user.id && (
                        <Group gap="xs" justify="flex-end" wrap="nowrap">
                          <Button size="compact-sm" variant="subtle" aria-label={t("users.change_password_of", { name: u.display_name })}
                            onClick={() => setResetting(u)}>{t("account.change_password")}</Button>
                          <Button size="compact-sm" variant="subtle" color={u.is_active ? "bad" : undefined}
                            aria-label={t(u.is_active ? "users.deactivate_of" : "users.activate_of", { name: u.display_name })}
                            loading={toggle.isPending && toggle.variables?.id === u.id} onClick={() => (u.is_active ? setStopping(u) : toggle.mutate(u))}>
                            {u.is_active ? t("users.deactivate") : t("users.activate")}
                          </Button>
                        </Group>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Panel>
      <AddPartnerAccount opened={adding === "partner"} onClose={() => setAdding(null)} users={data ?? []} />
      <UserForm opened={adding === "user"} onClose={() => setAdding(null)} />
      <ResetPassword user={resetting} onClose={() => setResetting(null)} />
      <ConfirmModal opened={stopping !== null} onClose={() => setStopping(null)} busy={toggle.isPending}
        title={t("users.deactivate_title", { name: stopping?.display_name ?? "" })}
        body={t("users.deactivate_body", { name: stopping?.display_name ?? "" })}
        confirmLabel={t("users.deactivate")} onConfirm={() => { if (stopping) toggle.mutate(stopping); }} />
    </div>
  );
}

/** A partner's own account: an admin tied to that partner (only partners without one are offered). */
function AddPartnerAccount({ opened, onClose, users }: { opened: boolean; onClose: () => void; users: User[] }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const partners = useQuery({ queryKey: ["partners", "list"], queryFn: partnersApi.partners, enabled: opened });
  const taken = new Set(users.map((u) => u.partner_id));
  const [partnerId, setPartnerId] = useState<string | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [touched, setTouched] = useState(false);
  const partner = partners.data?.find((p) => String(p.id) === partnerId);
  const reset = () => { setPartnerId(null); setUsername(""); setPassword(""); setTouched(false); onClose(); };
  const add = useMutation({
    mutationFn: () => api<User>("/api/users", { method: "POST", body: { username: username.trim().toLowerCase(), display_name: partner?.name, password, role: "admin", partner_id: partner?.id } }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: USERS_KEY }); reset(); },
  });
  // Any name, in any language: only a blank one or one over the 64-character column is refused.
  const validName = username.trim().length >= 1 && username.trim().length <= 64;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (partner && validName && password.length >= MIN_PASSWORD) add.mutate();
  };
  return (
    <Modal opened={opened} onClose={reset} title={t("users.add_partner")} centered>
      <form onSubmit={submit} noValidate>
        <Stack gap="md">
          <Text size="sm">{t("users.partner_scope")}</Text>
          <Select label={t("users.partner")} value={partnerId} onChange={setPartnerId} allowDeselect={false} error={touched && !partner ? t("errors.required") : undefined}
            data={(partners.data ?? []).filter((p) => !taken.has(p.id)).map((p) => ({ value: String(p.id), label: p.name }))} comboboxProps={{ withinPortal: false }} />
          <TextInput label={t("users.username")} description={t("users.username_hint")} dir="auto" autoComplete="off" value={username} error={touched && !validName ? t("users.username_bad") : undefined} onChange={(e) => setUsername(e.currentTarget.value)} />
          <PasswordInput label={t("login.password")} description={t("users.password_hint", { count: MIN_PASSWORD })} dir="ltr" autoComplete="new-password" value={password} error={touched && password.length < MIN_PASSWORD ? t("users.password_short", { count: MIN_PASSWORD }) : undefined} onChange={(e) => setPassword(e.currentTarget.value)} />
          <ErrorAlert error={add.error} />
          <Group justify="flex-end">
            <Button variant="default" onClick={reset}>{t("common.cancel")}</Button>
            <Button type="submit" loading={add.isPending}>{t("users.create")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** Any other account, with its role (what the old settings page offered). */
function UserForm({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [f, setF] = useState({ username: "", display_name: "", password: "", role: "viewer" as Role });
  const s = useSave(() => api<User>("/api/users", { method: "POST", body: f }), "users",
    () => { setF({ username: "", display_name: "", password: "", role: "viewer" }); onClose(); });
  return (
    <FormModal title={t("settings.add_user")} opened={opened} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (f.username && f.display_name && f.password ? s.save() : s.setError(t("common.required")))}>
      <TextInput label={t("users.username")} value={f.username} onChange={(e) => setF({ ...f, username: e.currentTarget.value })} dir="ltr" maxLength={64} />
      <TextInput label={t("users.name")} value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.currentTarget.value })} maxLength={128} />
      <Select label={t("users.role")} value={f.role} allowDeselect={false} onChange={(v) => setF({ ...f, role: (v as Role) ?? "viewer" })}
        data={(["viewer", "editor", "partner_manager", "admin"] as const).map((r) => ({ value: r, label: t(`roles.${r}`) }))} />
      <PasswordInput label={t("users.new_password")} description={t("users.password_hint", { count: MIN_PASSWORD })} value={f.password}
        onChange={(e) => setF({ ...f, password: e.currentTarget.value })} dir="ltr" autoComplete="new-password" />
    </FormModal>
  );
}

function ResetPassword({ user, onClose }: { user: User | null; onClose: () => void }) {
  const { t } = useTranslation();
  const [password, setPassword] = useState("");
  const close = () => { setPassword(""); onClose(); };
  const save = useMutation({
    mutationFn: () => api<void>(`/api/users/${user?.id}/password`, { method: "POST", body: { new_password: password } }),
    onSuccess: close,
  });
  return (
    <Modal opened={!!user} onClose={close} title={t("users.reset_password", { name: user?.display_name })} centered>
      <form onSubmit={(e) => { e.preventDefault(); if (password.length >= MIN_PASSWORD) save.mutate(); }} noValidate>
        <Stack gap="md">
          <Text size="sm">{t("users.reset_hint")}</Text>
          <PasswordInput label={t("users.new_password")} description={t("users.password_hint", { count: MIN_PASSWORD })} dir="ltr" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.currentTarget.value)} />
          <ErrorAlert error={save.error} />
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>{t("common.cancel")}</Button>
            <Button type="submit" loading={save.isPending} disabled={password.length < MIN_PASSWORD}>{t("common.save")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
