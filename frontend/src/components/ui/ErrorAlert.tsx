import { Alert, type AlertProps } from "@mantine/core";
import { useTranslation } from "react-i18next";

import { errorMessage, isCancelled } from "../../lib/format";

/** A failed request in words, in the red alert every page uses; nothing at all when there is no
 *  error or when the person only cancelled the action-password question. */
export function ErrorAlert({ error, ...props }: { error: unknown } & Omit<AlertProps, "children" | "color">) {
  const { t } = useTranslation();
  if (!error || isCancelled(error)) return null;
  return <Alert color="bad" variant="light" role="alert" {...props}>{errorMessage(t, error)}</Alert>;
}
