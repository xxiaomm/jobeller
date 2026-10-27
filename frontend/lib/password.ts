export const PASSWORD_REQUIREMENTS =
  "Password must be 10–16 characters and include at least one lowercase letter, one uppercase letter, one digit, and one special character (e.g. !@#$%).";

const SPECIAL_CHARACTERS = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~";

export function isValidNewPassword(password: string): boolean {
  const length = Array.from(password).length;
  return (
    length >= 10 &&
    length <= 16 &&
    /[a-z]/.test(password) &&
    /[A-Z]/.test(password) &&
    /[0-9]/.test(password) &&
    Array.from(password).some((character) => SPECIAL_CHARACTERS.includes(character))
  );
}
