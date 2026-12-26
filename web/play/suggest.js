// The sounds to offer while someone types a guess: every one with a word that
// starts with what's typed, those that begin with it first. "ch" finds
// "chainsaw" and "church bell", then "computer chime".

const tidy = (s) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trimStart();

/** Up to `limit` of `labels` that fit the `typed` text; none for an empty box. */
export function suggest(labels, typed, limit = 6) {
  const start = tidy(typed);
  if (!start) return [];
  const first = [], later = [];
  for (const label of labels) {
    const words = tidy(label) + " ";          // so a finished word and a space still fit
    if (words.startsWith(start)) first.push(label);
    else if (words.includes(" " + start)) later.push(label);
  }
  return [...first, ...later].slice(0, limit);
}
