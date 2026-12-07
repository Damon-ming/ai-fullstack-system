import { ClientErrorCode } from "@ming/biz-common-net-api";
import { i18n, registerNS } from "@ming/i18n";
import enUS from "./locales/en-US.json";
import zhCN from "./locales/zh-CN.json";
import zhHK from "./locales/zh-HK.json";

registerNS("net-messages", enUS, zhCN, zhHK);

export type NetMessageKey =
  | "error.timeout"
  | "error.unreachable"
  | "error.cancelled"
  | "error.requestFailed"
  | "error.httpStatus"
  | "error.rateLimited";

/** Resolve a transport status to its localized phrase; server business errors remain server-owned. */
export function getNetMessage(
  source: "server" | "http" | "client" | undefined,
  code: number | undefined,
): string | undefined {
  if (!source || source === "server" || code === undefined) return undefined;

  let key: NetMessageKey;
  let params: { status: number } | undefined;

  if (source === "client") {
    switch (code) {
      case ClientErrorCode.NET_TIMEOUT:
        key = "error.timeout";
        break;
      case ClientErrorCode.NET_UNREACHABLE:
        key = "error.unreachable";
        break;
      case ClientErrorCode.CONFIG_CANCEL:
        key = "error.cancelled";
        break;
      default:
        key = "error.requestFailed";
    }
  } else if (code === 429) {
    key = "error.rateLimited";
  } else {
    key = "error.httpStatus";
    params = { status: code };
  }

  return i18n.t(key, { ns: "net-messages", ...(params ?? {}) });
}
