"""Lenient English answer checking and pinyin helpers (ported from the standalone Hanzi Widget)."""
import difflib
import html
import re
import unicodedata

STOP = {"to", "be", "a", "an", "the", "of", "sb", "sth", "sbs", "ones", "oneself", "someone",
        "something", "somebody", "for", "in", "on", "at", "with", "is", "are", "or", "and", "etc",
        "as", "by", "from", "it", "its", "one", "do", "used", "particle"}

JUNK = re.compile(r"(\(abbr\. for|^(variant of|old variant|also pr\.|also written|surname|see |used in |abbr\. for|"
                  r"japanese|archaic|\(archaic|\(old\)|\(Tw\)|erhua variant|\(dialect\)))", re.I)


def strip_html(s):
    s = re.sub(r"<br\s*/?>|</div>|</p>", "\n", s or "", flags=re.I)
    s = re.sub(r"\[sound:[^\]]*\]", "", s)
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def meanings_of(field):
    """Split a Meaning field into individual meanings (lines or semicolons)."""
    text = strip_html(field)
    parts = [p.strip() for p in re.split(r"[\n;]", text) if p.strip()]
    return parts or [text]


def display_meanings(meanings):
    shown = [m for m in meanings if not JUNK.match(m)]
    return shown or meanings[:1]


def _base(s):
    s = s.lower()
    s = re.sub(r"\[[^\]]*\]", " ", s)          # pinyin in brackets
    s = re.sub(r"[^\x00-\x7f]", " ", s)          # hanzi etc.
    s = s.replace("'s", "s").replace("'", "")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(to be |to |a |an |the )", "", s)
    return s


def _stem(w):
    for suf, rep in (("ies", "y"), ("ing", ""), ("ed", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + rep
    return w


def _content(s):
    return {_stem(w) for w in s.split() if w not in STOP}


def _candidates(meanings):
    out = []
    for m in meanings:
        m = re.sub(r"\bCL:.*", "", m)
        for part in re.split(r"[;,/]", m):
            no_paren = _base(re.sub(r"\([^)]*\)", " ", part))
            with_paren = _base(part.replace("(", " ").replace(")", " "))
            inner = re.findall(r"\(([^)]*)\)", part)
            for c in [no_paren, with_paren] + [_base(i) for i in inner if "used" not in i]:
                if c and c not in out:
                    out.append(c)
    return out


def _pinyin_key(s):
    s = unicodedata.normalize("NFD", s.lower().replace("ü", "u").replace("u:", "u").replace("v", "u"))
    return re.sub(r"[^a-z]", "", "".join(c for c in s if not unicodedata.combining(c)))


def is_pinyin_answer(answer, pinyin):
    """True if the user typed the word's pinyin (tones/spaces optional) instead of its meaning."""
    a = _pinyin_key(answer)
    return bool(a) and a == _pinyin_key(pinyin)


def check_answer(answer, meanings):
    """True if answer means the same as one of meanings: synonyms, partial phrases and small typos pass."""
    cands = _candidates(meanings)
    parts = [p for p in re.split(r"[,;/]|\bor\b", answer.lower()) if p.strip()]
    for p in parts:
        a = _base(p)
        if not a:
            continue
        ca = _content(a)
        for c in cands:
            if a == c:
                return True
            if len(a) >= 4 and difflib.SequenceMatcher(None, a, c).ratio() >= 0.84:
                return True
            cc = _content(c)
            if ca and cc:
                if ca <= cc and len(ca) * 2 >= len(cc):
                    return True
                if cc <= ca and len(ca) <= len(cc) + 1:
                    return True
                if len(ca) == len(cc) == 1:
                    x, y = next(iter(ca)), next(iter(cc))
                    if len(x) >= 4 and difflib.SequenceMatcher(None, x, y).ratio() >= 0.8:
                        return True
    return False


# ---- pinyin syllables and tones (the deck writes pinyin without spaces: "bàba", "Zhōngguó")
_TONE_MARKS = {"̄": 1, "́": 2, "̌": 3, "̀": 4}
_VOWELS = "aeiouüv"
_SYLLABLE = re.compile(
    r"(zh|ch|sh|[bpmfdtnlgkhjqxrzcsyw])?"   # initial
    r"([aeiouüv]+)"                           # vowel cluster
    r"(ng(?![aeiouüv])|n(?![aeiouüv])|r(?![aeiouüv]))?",  # final consonant, unless it starts the next syllable
    re.I)


def split_pinyin(pinyin):
    """Split 'Zhōngguó' into ['Zhōng', 'guó']; spaces and apostrophes are honoured."""
    out = []
    for chunk in re.split(r"[\s'’]+", strip_html(pinyin)):
        base = unicodedata.normalize("NFD", chunk)
        plain = "".join(c for c in base if not unicodedata.combining(c))
        # map positions in the plain string back to the accented one
        idx, pos = [], 0
        for ch in base:
            if not unicodedata.combining(ch):
                idx.append(pos)
            pos += 1
        idx.append(len(base))
        i = 0
        while i < len(plain):
            m = _SYLLABLE.match(plain, i)
            if not m or m.end() == i:
                out.append(unicodedata.normalize("NFC", base[idx[i]:]))
                break
            out.append(unicodedata.normalize("NFC", base[idx[i]:idx[m.end()]]))
            i = m.end()
    return [s for s in out if s]


def tone_of(syllable):
    for ch in unicodedata.normalize("NFD", syllable):
        if ch in _TONE_MARKS:
            return _TONE_MARKS[ch]
    return 5
