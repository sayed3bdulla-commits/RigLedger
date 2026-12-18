import { Alert, Button, Group, Modal, PasswordInput, Stack, Text } from "@mantine/core";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, setActionPasswordPrompt } from "../api/client";
import { intApi } from "../api/integrations";
import { useAuth } from "../auth/AuthProvider";
import { errorMessage } from "../lib/format";

type Reason = "required" | "not_set" | "wrong";

/** Stands between every action and the server: when the server asks for the action password, this
 *  asks the person, and the action carries on once it's given. The password is never kept.
 *  There is one password, the owner's: anyone else gets it from them when they need to act. */
export function ActionPasswordGate() {
  const { t } = useTranslation();
  const isOwner = useAuth().me?.user.is_owner ?? false;
  const [reason, setReason] = useState<Reason | null>(null);
  const answer = useRef<((password: string | null) => void) | null>(null);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const [password, setPassword] = useState("");
  const [account, setAccount] = useState("");
  const [repeat, setRepeat] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setActionPasswordPrompt((why) => {
      // One question at a time, whatever else is waiting.
      const asked = queue.current.then(() => new Promise<string | null>((resolve) => {
        answer.current = resolve;
        setProblem(null);
        setReason(why);
      }));
      queue.current = asked.catch(() => null);
      return asked;
    });
    return () => setActionPasswordPrompt(null);
  }, []);

  const finish = (result: string | null) => {
    setReason(null);
    setPassword(""); setAccount(""); setRepeat(""); setProblem(null);
    answer.current?.(result);
    answer.current = null;
  };
  const enter = (e: FormEvent) => {
    e.preventDefault();
    if (password) finish(password);
  };
  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (password !== repeat) { setProblem(t("monitoring.control_mismatch")); return; }
    setBusy(true);
    try {
      await intApi.setControlPassword(account, password);
      finish(password);
    } catch (err) {
      setProblem(err instanceof ApiError && err.code === "wrong_password" ? t("monitoring.wrong_password") : errorMessage(t, err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal opened={reason !== null} onClose={() => finish(null)} centered zIndex={1000} title={t(reason === "not_set" ? "action_password.set_title" : "action_password.title")}>
      {reason === "not_set" && !isOwner ? (
        <Stack gap="sm">
          <Text size="sm">{t("action_password.owner_must_set")}</Text>
          <Group justify="flex-end"><Button variant="default" onClick={() => finish(null)}>{t("common.close")}</Button></Group>
        </Stack>
      ) : reason === "not_set" ? (
        <form onSubmit={create}>
          <Stack gap="sm">
            <Text size="sm">{t("action_password.set_intro")}</Text>
            {problem && <Alert color="bad" variant="light" role="alert">{problem}</Alert>}
            <PasswordInput label={t("monitoring.account_password")} value={account} autoComplete="current-password" data-autofocus onChange={(e) => setAccount(e.currentTarget.value)} />
            <PasswordInput label={t("monitoring.control_new")} value={password} autoComplete="new-password" onChange={(e) => setPassword(e.currentTarget.value)} />
            <PasswordInput label={t("monitoring.control_repeat")} value={repeat} autoComplete="new-password" onChange={(e) => setRepeat(e.currentTarget.value)} />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => finish(null)}>{t("common.cancel")}</Button>
              <Button type="submit" loading={busy} disabled={!account || !password || !repeat}>{t("monitoring.control_save")}</Button>
            </Group>
          </Stack>
        </form>
      ) : (
        <form onSubmit={enter}>
          <Stack gap="sm">
            <Text size="sm">{t(isOwner ? "action_password.intro" : "action_password.intro_partner")}</Text>
            {reason === "wrong" && <Alert color="bad" variant="light" role="alert">{t("monitoring.wrong_password")}</Alert>}
            <PasswordInput label={t("action_password.label")} value={password} autoComplete="off" data-autofocus onChange={(e) => setPassword(e.currentTarget.value)} />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => finish(null)}>{t("common.cancel")}</Button>
              <Button type="submit" disabled={!password}>{t("action_password.confirm")}</Button>
            </Group>
          </Stack>
        </form>
      )}
    </Modal>
  );
}

/** The owner's, after lending the password out, or if it's forgotten: it takes the sign-in password,
 *  never the old one. */
export function ChangeActionPassword({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [account, setAccount] = useState("");
  const [fresh, setFresh] = useState("");
  const [repeat, setRepeat] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const close = () => { setAccount(""); setFresh(""); setRepeat(""); setProblem(null); onClose(); };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (fresh !== repeat) { setProblem(t("monitoring.control_mismatch")); return; }
    setBusy(true);
    try {
      await intApi.setControlPassword(account, fresh);
      close();
    } catch (err) {
      setProblem(err instanceof ApiError && err.code === "wrong_password" ? t("monitoring.wrong_password") : errorMessage(t, err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened={opened} onClose={close} centered title={t("action_password.change")}>
      <form onSubmit={save}>
        <Stack gap="sm">
          {problem && <Alert color="bad" variant="light" role="alert">{problem}</Alert>}
          <PasswordInput label={t("monitoring.account_password")} value={account} autoComplete="current-password" data-autofocus onChange={(e) => setAccount(e.currentTarget.value)} />
          <PasswordInput label={t("monitoring.control_new")} value={fresh} autoComplete="new-password" onChange={(e) => setFresh(e.currentTarget.value)} />
          <PasswordInput label={t("monitoring.control_repeat")} value={repeat} autoComplete="new-password" onChange={(e) => setRepeat(e.currentTarget.value)} />
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>{t("common.cancel")}</Button>
            <Button type="submit" loading={busy} disabled={!account || !fresh || !repeat}>{t("monitoring.control_save")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
