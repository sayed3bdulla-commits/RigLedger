import { PasswordInput } from "@mantine/core";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/client";
import { FormModal, useSave } from "./FormModal";

/** Any signed-in user can change their own password; other sessions are signed out. */
export function ChangePasswordModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const s = useSave(
    () => api<void>("/api/auth/change-password", { method: "POST", body: { current_password: current, new_password: next } }),
    "auth",
    () => { setCurrent(""); setNext(""); onClose(); },
  );
  const error = s.error?.includes("wrong_current_password") ? t("account.wrong_current") : s.error;
  return (
    <FormModal title={t("account.change_password")} opened={opened} onClose={onClose} error={error} busy={s.busy}
      onSubmit={() => (current && next ? s.save() : s.setError(t("common.required")))}>
      <PasswordInput label={t("account.current_password")} value={current} onChange={(e) => setCurrent(e.currentTarget.value)}
        dir="ltr" autoComplete="current-password" />
      <PasswordInput label={t("account.new_password")} description={t("settings.password_rules")} value={next}
        onChange={(e) => setNext(e.currentTarget.value)} dir="ltr" autoComplete="new-password" />
    </FormModal>
  );
}
