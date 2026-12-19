import {
  Alert,
  Box,
  Button,
  Center,
  Checkbox,
  Group,
  PasswordInput,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthProvider";
import { LanguageToggle } from "../components/LanguageToggle";
import { LogoMark, Wordmark } from "../components/ui/Wordmark";
import { errorMessage } from "../lib/format";

export function LoginPage() {
  const { t } = useTranslation();
  const { me, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  // Off unless ticked: its own hint says to leave it off on a device others use.
  const [remember, setRemember] = useState(false);
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const from = (location.state as { from?: string } | null)?.from ?? "/";
  if (me) return <Navigate to={from} replace />;

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (!username.trim() || !password) return;
    setSubmitting(true);
    setError(null);
    try {
      await login(username, password, remember);
      navigate(from, { replace: true });
    } catch (err) {
      setError(errorMessage(t, err));
      setPassword("");
      setTouched(false); // the server error explains the problem; don't add "required" on top
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Center mih="100dvh" px="md">
      <Box w="100%" maw={380}>
        <Group justify="flex-end" mb="xl">
          <LanguageToggle />
        </Group>
        <Stack gap={6} mb="xl">
          <Title order={1} fz={34} className="login-brand">
            <LogoMark size={44} />
            <Wordmark size="lg" />
          </Title>
          {/* Brand motif: the product's actual/estimate fills, one bar per partner. */}
          <div className="brand-strip" aria-hidden>
            <span className="nature-actual" />
            <span className="nature-actual" />
            <span className="nature-estimate" />
          </div>
          <Text c="dimmed" size="sm" mt={4}>
            {t("app.tagline")}
          </Text>
        </Stack>

        <form onSubmit={onSubmit} noValidate aria-label={t("login.title")}>
          <Stack gap="md">
            {error && (
              <Alert color="bad" variant="light" role="alert">
                {error}
              </Alert>
            )}
            <TextInput
              label={t("login.username")}
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.currentTarget.value)}
              error={touched && !username.trim() ? t("errors.required") : undefined}
              dir="auto" /* usernames may be in any language */
              autoFocus
            />
            <PasswordInput
              label={t("login.password")}
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.currentTarget.value)}
              error={touched && !password ? t("errors.required") : undefined}
              dir="ltr"
            />
            <Checkbox label={t("login.remember")} description={t("login.remember_hint")} checked={remember} onChange={(e) => setRemember(e.currentTarget.checked)} />
            <Button type="submit" loading={submitting} fullWidth mt="xs">
              {submitting ? t("login.submitting") : t("login.submit")}
            </Button>
          </Stack>
        </form>
      </Box>
    </Center>
  );
}
