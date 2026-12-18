import { Button, useDirection } from "@mantine/core";
import { useTranslation } from "react-i18next";

import {
  applyDocumentLanguage,
  directionOf,
  rememberLanguage,
  type Language,
} from "../i18n";

export function LanguageToggle() {
  const { t, i18n } = useTranslation();
  const { setDirection } = useDirection();
  const next: Language = i18n.language === "ar" ? "en" : "ar";

  const switchTo = () => {
    void i18n.changeLanguage(next);
    rememberLanguage(next);
    applyDocumentLanguage(next);
    setDirection(directionOf(next));
  };

  return (
    <Button variant="subtle" size="compact-sm" onClick={switchTo} lang={next}>
      {t("header.language")}
    </Button>
  );
}
