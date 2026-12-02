// corpus/src/index.ts
import { registerNS } from "@ming/i18n";
import enUS from "./locales/en-US.json";
import zhCN from "./locales/zh-CN.json";
import zhHK from "./locales/zh-HK.json";

registerNS("corpus", enUS, zhCN, zhHK);

export * from "./api";
export * from "./hook";
export * from "./ui";
