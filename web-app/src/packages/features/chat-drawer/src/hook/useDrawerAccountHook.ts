import { useAccountStore } from "@ming/store/biz/account-state";
import {
  useAccount,
  useAccountLogoutHook,
} from "@ming/feature-account-api";

export function useDrawerAccountHook() {
  const { profile: account } = useAccount();
  const openAccount = useAccountStore((s) => s.openDialog);
  const { logout, logoutError, loggingOut } = useAccountLogoutHook();

  return { account, openAccount, logout, logoutError, loggingOut };
}
