import { SegmentedControl, Tooltip, useMantineColorScheme, VisuallyHidden, type MantineColorScheme } from "@mantine/core";
import { IconDeviceDesktop, IconMoon, IconSun } from "@tabler/icons-react";
import { useTranslation } from "react-i18next";

const CHOICES: { value: MantineColorScheme; Icon: typeof IconSun }[] = [
  { value: "light", Icon: IconSun },
  { value: "dark", Icon: IconMoon },
  { value: "auto", Icon: IconDeviceDesktop },
];

/** Light, dark, or the device's own setting. Mantine keeps the choice in this browser. */
export function ThemeSwitch() {
  const { t } = useTranslation();
  const { colorScheme, setColorScheme } = useMantineColorScheme();
  return (
    <SegmentedControl
      size="xs"
      radius="md"
      aria-label={t("theme.label")}
      value={colorScheme}
      onChange={(v) => setColorScheme(v as MantineColorScheme)}
      data={CHOICES.map(({ value, Icon }) => ({
        value,
        label: (
          <Tooltip label={t(`theme.${value}`)} withArrow openDelay={300}>
            <span style={{ display: "flex", alignItems: "center", justifyContent: "center", minWidth: 24, minHeight: 24 }}>
              <Icon size={15} stroke={1.8} aria-hidden />
              <VisuallyHidden>{t(`theme.${value}`)}</VisuallyHidden>
            </span>
          </Tooltip>
        ),
      }))}
    />
  );
}
