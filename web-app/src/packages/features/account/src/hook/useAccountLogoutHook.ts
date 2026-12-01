import { useState } from "react";
import { useTranslation } from "@ming/i18n";
import { useAccountStore } from "@ming/store/biz/account-state";
import { logout as logoutApi } from "../api";
import { invalidateLocalSession } from "./session-lifecycle";

/** Logout orchestration shared with the account UI entry point. */
export function useAccountLogoutHook() {
  const closeDialog = useAccountStore((state) => state.closeDialog);
  const { t } = useTranslation("account");
  const [logoutError, setLogoutError] = useState("");
  const [loggingOut, setLoggingOut] = useState(false);

  const logout = async () => {
    if (loggingOut) return;
    setLogoutError("");
    setLoggingOut(true);
    try {
      await logoutApi();
      invalidateLocalSession();
      closeDialog();
    } catch {
      setLogoutError(t("dialog.logoutError"));
    } finally {
      setLoggingOut(false);
    }
  };

  return { logout, logoutError, loggingOut };
}
