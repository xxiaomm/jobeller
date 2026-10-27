import { describe, expect, it } from "vitest";

import { isValidNewPassword } from "./password";

describe("new password policy", () => {
  it.each(["Abcdef12!@", "Abcdefghijkl12!@", "Abcdef12!😀"])(
    "accepts valid password %s", (password) => {
      expect(isValidNewPassword(password)).toBe(true);
    },
  );

  it.each([
    "Aa1!short", "Aa1!" + "x".repeat(13), "lowercase1!", "UPPERCASE1!",
    "NoDigitsHere!", "NoSymbols123", "Abcdefg12 ", "Abcdefg12中",
    "a".repeat(73), "中".repeat(25),
  ])("rejects invalid password %s", (password) => {
    expect(isValidNewPassword(password)).toBe(false);
  });
});
