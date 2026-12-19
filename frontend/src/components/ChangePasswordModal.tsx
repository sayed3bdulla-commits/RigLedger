import { PasswordInput } from "@mantine/core";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import { MIN_PASSWORD } from "../lib/panel";
import { FormModal, useSave } from "./FormModal";

/** Any signed-in user can change their own password; other sessions are signed out. Closing the
 *  window forgets what was typed, so it opens empty next time. */
export function ChangePasswordModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [touched, setTouched] = useState(false);
  const close = () => { setCurrent(""); setNext(""); setRepeat(""); setTouched(false); s.setError(null); onClose(); };
  const s = useSave(
    () => api<void>("/api/auth/change-password", { method: "POST", body: { current_password: current, new_password: next } }),
    "auth",
    () => close(),
  );
  const error = s.error?.includes("wrong_current_password") ? t("account.wrong_current") : s.error;
  const mismatch = repeat !== "" && repeat !== next;
  const submit = () => {
    setTouched(true);
    if (current && next && repeat && !mismatch) s.save();
  };
  return (
    <FormModal title={t("account.change_password")} opened={opened} onClose={close} error={error} busy={s.busy} onSubmit={submit}>
      <PasswordInput label={t("account.current_password")} value={current} onChange={(e) => setCurrent(e.currentTarget.value)}
        dir="ltr" autoComplete="current-password" withAsterisk error={touched && !current ? t("common.required") : undefined} />
      <PasswordInput label={t("account.new_password")} description={t("users.password_hint", { count: MIN_PASSWORD })} value={next}
        onChange={(e) => setNext(e.currentTarget.value)} dir="ltr" autoComplete="new-password" withAsterisk
        error={touched && !next ? t("common.required") : undefined} />
      <PasswordInput label={t("account.repeat_password")} value={repeat} onChange={(e) => setRepeat(e.currentTarget.value)}
        dir="ltr" autoComplete="new-password" withAsterisk
        error={mismatch ? t("account.mismatch") : touched && !repeat ? t("common.required") : undefined} />
    </FormModal>
  );
}
