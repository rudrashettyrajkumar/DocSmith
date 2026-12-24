/** API keys live in memory only. They are written to localStorage when the user
 * ticks "Remember on this device", and removed as soon as it is unticked. */

export type Keys = Record<string, string>;

const REMEMBER = "agent-remember-keys";
const PREFIX = "agent-key-";

export const isRemembering = () => localStorage.getItem(REMEMBER) === "1";

const storedKeyNames = () => Object.keys(localStorage).filter((name) => name.startsWith(PREFIX));

export function loadKeys(): Keys {
  if (!isRemembering()) {
    forgetKeys(); // earlier versions saved keys without asking
    return {};
  }
  return Object.fromEntries(storedKeyNames().map((name) => [name.slice(PREFIX.length), localStorage.getItem(name) ?? ""]));
}

export function rememberKeys(keys: Keys) {
  localStorage.setItem(REMEMBER, "1");
  for (const [provider, key] of Object.entries(keys)) {
    if (key.trim()) localStorage.setItem(PREFIX + provider, key.trim());
    else localStorage.removeItem(PREFIX + provider);
  }
}

export function forgetKeys() {
  localStorage.removeItem(REMEMBER);
  storedKeyNames().forEach((name) => localStorage.removeItem(name));
}
