import type { TFunction } from "i18next";
import type { LibraryItem } from "../api/sections";

export function itemName(t: TFunction, item: LibraryItem): string {
  if (item.declaration) return item.declaration;
  const firstLine = item.natural?.split("\n", 1)[0]?.trim();
  if (firstLine) return firstLine;
  return t(`library.kinds.${item.kind ?? "item"}`, { defaultValue: item.kind ?? item.logical_key });
}
