// Acoustic word clocks are absolute. A moved line must move them by the
// same delta; an incompatible resize/legacy payload must use the renderer's
// synthesized fallback rather than retaining clocks outside the new line.
//
// Words stay usable when they still spell the visible text and sit in the
// line window. A first clock more than WORD_ONSET_SKEW_S after the line start
// is kept on an untouched line (the caption may open early) and dropped when
// a resize moves the window away from those clocks.

export const WORD_ONSET_SKEW_S = 0.5;

export function wordKey(value) {
  return String(value ?? "").normalize("NFC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
}

export function wordsMatchText(words, text) {
  const tokens = String(text || "").split(/\s+/).map(wordKey).filter(Boolean);
  const got = (Array.isArray(words) ? words : []).map((word) => wordKey(word?.word)).filter(Boolean);
  return tokens.length > 0 && tokens.length === got.length && tokens.every((token, index) => token === got[index]);
}

export function validSegmentWords(words, start, end, text) {
  let previous = start;
  const clocksOk = Array.isArray(words) && words.length > 0 && words.every(word => {
    const valid = word && typeof word.word === "string"
      && Number.isFinite(word.start) && Number.isFinite(word.end)
      && word.start >= start - 1e-4 && word.end <= end + 1e-4
      && word.start >= previous - 0.05 && word.end > word.start;
    if (valid) previous = word.end;
    return valid;
  });
  if (!clocksOk) return false;
  if (text != null && String(text).trim() && !wordsMatchText(words, text)) return false;
  return true;
}

export function applyWordClock(segment) {
  if (!segment || typeof segment !== "object") return segment;
  const text = typeof segment.text === "string" ? segment.text : String(segment.text ?? "");
  if (!text.trim()) return segment;
  const start = Number(segment.start);
  const end = Number(segment.end);
  if (segment.words_stale && Array.isArray(segment.words) && segment.words.length) {
    const { words: _dropped, ...rest } = segment;
    return { ...rest, words_stale: true };
  }
  if (validSegmentWords(segment.words, start, end, text)) {
    if (!segment.words_stale) return segment;
    const { words_stale: _stale, ...rest } = segment;
    return rest;
  }
  if (!Array.isArray(segment.words) || segment.words.length === 0) return segment;
  const { words: _dropped, ...rest } = segment;
  return { ...rest, words_stale: true };
}

export function updateSegmentTiming(segment, start, end) {
  const { words, ...rest } = segment;
  const next = { ...rest, start, end };
  const delta = start - Number(segment.start);
  const isMove = Math.abs(delta - (end - Number(segment.end))) < 1e-4;
  if (isMove && validSegmentWords(words, Number(segment.start), Number(segment.end), segment.text)) {
    next.words = words.map(word => ({ ...word, start: word.start + delta, end: word.end + delta }));
  } else if (validSegmentWords(words, start, end, segment.text)
      && words[0].start - start <= WORD_ONSET_SKEW_S) {
    next.words = words;
  } else if (Array.isArray(words) && words.length) {
    next.words_stale = true;
  }
  return applyWordClock(next);
}
